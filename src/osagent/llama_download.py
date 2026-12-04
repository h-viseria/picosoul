"""Download a Linux llama-server binary when missing (PicoSoul live / WSL)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from osagent.paths import external_dir, llama_bin_dir, writable_state_dir


GITHUB_API_LATEST = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
# Qwen3.5 (qwen35 + MTP) needs llama.cpp ≥ b9180; never fall back below that.
MIN_BUILD_FOR_QWEN35 = 9180
FALLBACK_TAG = "b9452"
FALLBACK_URL = (
    f"https://github.com/ggml-org/llama.cpp/releases/download/{FALLBACK_TAG}/"
    f"llama-{FALLBACK_TAG}-bin-ubuntu-x64.tar.gz"
)


def _which(name: str) -> str | None:
    return shutil.which(name)


def _run(argv: list[str], *, timeout: int = 600) -> tuple[int, str, str]:
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return (
            int(completed.returncode),
            (completed.stdout or "").strip(),
            (completed.stderr or "").strip(),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_suffix(dest.suffix + ".partial")
    if partial.exists():
        partial.unlink()
    if _which("curl"):
        code, _, err = _run(
            [
                "curl",
                "-fL",
                "--retry",
                "3",
                "--connect-timeout",
                "30",
                "-A",
                "osagent-llama-download",
                "-o",
                str(partial),
                url,
            ],
            timeout=900,
        )
    elif _which("wget"):
        code, _, err = _run(["wget", "-O", str(partial), url], timeout=900)
    else:
        raise RuntimeError("Need curl or wget to download llama-server")
    if code != 0 or not partial.is_file() or partial.stat().st_size < 1000:
        raise RuntimeError(f"Download failed: {err or code}")
    partial.replace(dest)


def _pick_linux_asset(release: dict) -> tuple[str, str] | None:
    """Return (name, browser_download_url) for ubuntu-x64 CPU build."""
    assets = release.get("assets") or []
    ranked: list[tuple[int, str, str]] = []
    for asset in assets:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        low = name.lower()
        if "ubuntu" not in low or "x64" not in low:
            continue
        if "vulkan" in low or "s390" in low or "cuda" in low:
            continue
        score = 0
        if low.endswith(".tar.gz"):
            score += 2
        if low.endswith(".zip"):
            score += 1
        if "bin-ubuntu-x64" in low:
            score += 5
        ranked.append((score, name, url))
    if not ranked:
        return None
    ranked.sort(reverse=True)
    return ranked[0][1], ranked[0][2]


def resolve_linux_download() -> tuple[str, str]:
    """Return (filename, url) for the Linux llama-server archive."""
    if _which("curl"):
        code, out, _ = _run(
            [
                "curl",
                "-fsSL",
                "-A",
                "osagent-llama-download",
                GITHUB_API_LATEST,
            ],
            timeout=60,
        )
        if code == 0 and out:
            try:
                data = json.loads(out)
                picked = _pick_linux_asset(data)
                if picked:
                    return picked
            except json.JSONDecodeError:
                pass
    name = FALLBACK_URL.rsplit("/", 1)[-1]
    return name, FALLBACK_URL


def _extract_archive(archive: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".tar.gz") or name.endswith(".tgz"):
        code, _, err = _run(
            ["tar", "-xzf", str(archive), "-C", str(dest_dir)],
            timeout=120,
        )
        if code != 0:
            raise RuntimeError(f"tar extract failed: {err}")
        return
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive, "r") as zf:
            zf.extractall(dest_dir)
        return
    raise RuntimeError(f"Unsupported archive: {archive.name}")


def find_server_in(root: Path) -> Path | None:
    if not root.is_dir():
        return None
    for path in root.rglob("llama-server"):
        if path.is_file() and os.access(path, os.X_OK):
            return path
    for path in root.rglob("server"):
        if path.is_file() and path.name == "server" and os.access(path, os.X_OK):
            return path
    return None


def probe_llama_build(server: Path) -> int | None:
    """Return llama.cpp build number (e.g. 7248) or None if unknown."""
    code, out, err = _run([str(server), "--version"], timeout=15)
    text = f"{out}\n{err}"
    # "version: 6000 (…)" or "build: 7248 (…)"
    for pat in (
        r"\bbuild:\s*(\d+)\b",
        r"\bversion:\s*(\d+)\b",
        r"\bb(\d{4,5})\b",
    ):
        m = re.search(pat, text, re.I)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


def _find_existing_servers() -> list[Path]:
    found: list[Path] = []
    which = shutil.which("llama-server")
    if which:
        found.append(Path(which))
    for root in (
        llama_bin_dir(),
        external_dir() / "llama.cpp",
        Path("/var/lib/picosoul/llama.cpp"),
        Path.home() / ".local" / "share" / "picosoul" / "llama.cpp",
    ):
        hit = find_server_in(root)
        if hit and hit not in found:
            found.append(hit)
    return found


def _download_and_install(*, dest: Path) -> Path | None:
    print("Resolving llama.cpp Linux release…", flush=True)
    try:
        fname, url = resolve_linux_download()
    except Exception as exc:  # noqa: BLE001
        print(f"Could not resolve release: {exc}", file=sys.stderr)
        fname, url = FALLBACK_URL.rsplit("/", 1)[-1], FALLBACK_URL

    # Refuse known-too-old fallbacks if API pointed us at an ancient tag
    tag_m = re.search(r"llama-(b\d+)-", fname)
    if tag_m:
        try:
            build = int(tag_m.group(1).lstrip("b"))
            if build < MIN_BUILD_FOR_QWEN35:
                print(
                    f"Release {tag_m.group(1)} is too old for Qwen3.5; "
                    f"using {FALLBACK_TAG} instead.",
                    flush=True,
                )
                fname, url = FALLBACK_URL.rsplit("/", 1)[-1], FALLBACK_URL
        except ValueError:
            pass

    archive = dest / fname
    print(f"Downloading {url}", flush=True)
    try:
        _download(url, archive)
        _extract_archive(archive, dest)
    except Exception as exc:  # noqa: BLE001
        print(f"llama-server download failed: {exc}", file=sys.stderr)
        return None

    hit = find_server_in(dest)
    if not hit:
        print("Archive extracted but llama-server binary not found.", file=sys.stderr)
        return None
    try:
        hit.chmod(hit.stat().st_mode | 0o111)
    except OSError:
        pass
    link = dest / "llama-server"
    if hit.resolve() != link.resolve():
        try:
            if link.exists() or link.is_symlink():
                link.unlink()
            link.symlink_to(hit)
        except OSError:
            pass
    build = probe_llama_build(hit)
    print(
        f"llama-server ready: {hit}"
        + (f" (build {build})" if build else ""),
        flush=True,
    )
    return hit if hit.exists() else (link if link.exists() else hit)


def ensure_linux_llama_server(
    *,
    auto_yes: bool = False,
    min_build: int = MIN_BUILD_FOR_QWEN35,
) -> Path | None:
    """
    Ensure a native Linux llama-server exists and is new enough for Qwen3.5.
    Downloads official ubuntu-x64 build into writable state dir when missing/old.
    """
    if not sys.platform.startswith("linux"):
        return None

    for hit in _find_existing_servers():
        build = probe_llama_build(hit)
        if build is None:
            # Unknown version — try it, but prefer upgrading managed installs
            if "picosoul" in str(hit).replace("\\", "/"):
                print(
                    f"  Existing llama-server at {hit} has unknown build; "
                    f"will refresh (≥ b{min_build} needed for Qwen3.5).",
                    flush=True,
                )
                break
            return hit
        if build >= min_build:
            return hit
        print(
            f"  llama-server build {build} is too old for Qwen3.5 "
            f"(need ≥ b{min_build}). Upgrading…",
            flush=True,
        )
        break
    else:
        # No existing server
        if not auto_yes and sys.stdin.isatty():
            try:
                ans = input(
                    "Linux llama-server not found (or too old for Qwen3.5). "
                    "Download official ubuntu-x64 build from GitHub (~30–80 MB)? [y/N] "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if ans not in {"y", "yes"}:
                return None
        elif not auto_yes:
            return None

    dest = llama_bin_dir()
    # Clear stale binary so we don't keep picking build 7248
    stale = dest / "llama-server"
    try:
        if stale.is_symlink() or stale.is_file():
            stale.unlink()
    except OSError:
        pass
    return _download_and_install(dest=dest)


def llama_server_log_path() -> Path:
    return writable_state_dir() / "llama-server.log"
