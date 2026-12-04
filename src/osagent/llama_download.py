"""Download a Linux llama-server binary when missing (PicoSoul live / WSL)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from osagent.paths import external_dir, llama_bin_dir


GITHUB_API_LATEST = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
# Prefer official ubuntu CPU build; fall back to a known-good tag if API fails
FALLBACK_TAG = "b7248"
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
    # Prefer tar.gz then zip; prefer plain ubuntu-x64 over vulkan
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


def ensure_linux_llama_server(*, auto_yes: bool = False) -> Path | None:
    """
    Ensure a native Linux llama-server exists. Downloads official ubuntu-x64
    build into writable state dir when missing. Returns path or None.
    """
    if not sys.platform.startswith("linux"):
        return None

    # Already on PATH?
    which = shutil.which("llama-server")
    if which:
        return Path(which)

    # Already downloaded / shipped
    for root in (
        llama_bin_dir(),
        external_dir() / "llama.cpp",
        Path("/var/lib/picosoul/llama.cpp"),
        Path.home() / ".local" / "share" / "picosoul" / "llama.cpp",
    ):
        hit = find_server_in(root)
        if hit:
            return hit

    if not auto_yes and sys.stdin.isatty():
        try:
            ans = input(
                "Linux llama-server not found. Download official ubuntu-x64 build "
                "from GitHub (~15–30 MB)? [y/N] "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if ans not in {"y", "yes"}:
            return None
    elif not auto_yes:
        return None

    dest = llama_bin_dir()
    print(f"Resolving llama.cpp Linux release…")
    try:
        fname, url = resolve_linux_download()
    except Exception as exc:  # noqa: BLE001
        print(f"Could not resolve release: {exc}", file=sys.stderr)
        fname, url = FALLBACK_URL.rsplit("/", 1)[-1], FALLBACK_URL

    archive = dest / fname
    print(f"Downloading {url}")
    try:
        _download(url, archive)
        _extract_archive(archive, dest)
    except Exception as exc:  # noqa: BLE001
        print(f"llama-server download failed: {exc}", file=sys.stderr)
        return None

    hit = find_server_in(dest)
    if hit:
        try:
            hit.chmod(hit.stat().st_mode | 0o111)
        except OSError:
            pass
        # Convenience symlink on PATH-ish location
        link = dest / "llama-server"
        if hit.resolve() != link.resolve():
            try:
                if link.exists() or link.is_symlink():
                    link.unlink()
                link.symlink_to(hit)
            except OSError:
                pass
        print(f"llama-server ready: {hit}")
        return hit if hit.exists() else (link if link.exists() else hit)
    print("Archive extracted but llama-server binary not found.", file=sys.stderr)
    return None
