"""Deterministic first-run setup (no LLM): browser / office / PDF.

Order per app:
  1) Already on PATH → skip
  2) Portable on USB / persistence (AppImage or Firefox tarball) → offer link
  3) apt packages → offer install (Linux + apt only)

Default answer is No for every prompt. State is saved so we do not re-ask
completed/skipped items unless --first-run is passed.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from osagent.config import FirstRunConfig
from osagent.paths import config_dir, project_root
from osagent.platform_info import HostOS
from osagent.tools.linux_exec import package_manager, run_cmd, which


STATE_NAME = "first_run.json"


@dataclass
class BundleOffer:
    id: str
    title: str
    check_bins: tuple[str, ...]
    apt_packages: tuple[str, ...]
    # Relative name for ~/.local/bin symlink
    link_name: str
    # Filename patterns under portable roots (case-insensitive match on name)
    portable_name_contains: tuple[str, ...] = ()
    # Prefer these suffixes when scanning
    portable_suffixes: tuple[str, ...] = (".appimage",)


BUNDLES: tuple[BundleOffer, ...] = (
    BundleOffer(
        id="browser",
        title="Firefox browser",
        check_bins=("firefox", "firefox-esr"),
        apt_packages=("firefox-esr",),
        link_name="firefox",
        portable_name_contains=("firefox",),
        portable_suffixes=(".appimage",),
    ),
    BundleOffer(
        id="office",
        title="LibreOffice (Writer / Calc / Impress)",
        check_bins=("libreoffice", "soffice"),
        apt_packages=(
            "libreoffice-writer",
            "libreoffice-calc",
            "libreoffice-impress",
            "libreoffice-gtk3",
        ),
        link_name="libreoffice",
        portable_name_contains=("libreoffice",),
        portable_suffixes=(".appimage",),
    ),
    BundleOffer(
        id="pdf",
        title="PDF viewer (Evince)",
        check_bins=("evince",),
        apt_packages=("evince",),
        link_name="evince",
        portable_name_contains=(),
        portable_suffixes=(),
    ),
)


def _state_path() -> Path:
    env = os.environ.get("PICOSOUL_STATE_DIR") or os.environ.get("OSAGENT_MODELS_DIR")
    if env:
        base = Path(env).resolve().parent if "models" in Path(env).name.lower() else Path(env)
        # Prefer /var/lib/picosoul when models dir is under it
        for candidate in (
            Path("/var/lib/picosoul"),
            Path(env).resolve().parent,
            Path(env).resolve(),
        ):
            if candidate.as_posix().startswith("/var/lib/picosoul") or candidate.exists():
                try:
                    candidate.mkdir(parents=True, exist_ok=True)
                    return candidate / STATE_NAME
                except OSError:
                    pass
    live = Path("/var/lib/picosoul")
    if live.exists() or os.environ.get("PICOSOUL_ROOT"):
        try:
            live.mkdir(parents=True, exist_ok=True)
            return live / STATE_NAME
        except OSError:
            pass
    cfg = config_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    return cfg / STATE_NAME


def _load_state() -> dict[str, Any]:
    path = _state_path()
    if not path.is_file():
        return {"done": {}, "skipped": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("done", {})
            data.setdefault("skipped", {})
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"done": {}, "skipped": {}}


def _save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"  (could not save first-run state: {exc})", file=sys.stderr)


def _ask_yn(prompt: str) -> bool:
    if not sys.stdin.isatty():
        print(f"{prompt} [skipped: non-interactive]")
        return False
    try:
        answer = input(f"{prompt} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in {"y", "yes"}


def _bin_dir() -> Path:
    home = Path.home()
    d = home / ".local" / "bin"
    d.mkdir(parents=True, exist_ok=True)
    # Ensure PATH hint
    path_env = os.environ.get("PATH", "")
    if str(d) not in path_env.split(os.pathsep):
        os.environ["PATH"] = f"{d}{os.pathsep}{path_env}"
    return d


def _already_present(bundle: BundleOffer) -> str | None:
    for name in bundle.check_bins:
        hit = which(name)
        if hit:
            return hit
    return None


def _portable_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get("PICOSOUL_PORTABLE_DIR", "").strip()
    if env:
        roots.append(Path(env))
    roots.extend(
        [
            Path("/var/lib/picosoul/portable"),
            project_root() / "portable",
            Path.home() / "portable",
        ]
    )
    # Common removable mount points (Ventoy / USB) — shallow scan only
    def _add_named(base: Path, depth: int = 0) -> None:
        if depth > 3 or not base.is_dir():
            return
        try:
            children = list(base.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir():
                continue
            name = child.name.lower()
            if name in {"portable", "bundles"}:
                roots.append(child)
            if name == "picosoul":
                roots.append(child)
                roots.append(child / "portable")
                roots.append(child / "bundles")
            if depth < 2:
                _add_named(child, depth + 1)

    for base in (Path("/media"), Path("/mnt"), Path("/run/media")):
        _add_named(base)

    # Dedupe existing dirs
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            key = str(r.resolve()) if r.exists() else str(r)
        except OSError:
            key = str(r)
        if key in seen:
            continue
        seen.add(key)
        if r.is_dir():
            out.append(r)
    return out


def _iter_files_shallow(root: Path, max_depth: int = 4):
    """Yield files under root without descending forever."""
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        depth = 0 if str(rel) == "." else len(rel.parts)
        if depth >= max_depth:
            dirnames[:] = []
        for name in filenames:
            yield Path(dirpath) / name


def _find_portable(bundle: BundleOffer) -> Path | None:
    if not bundle.portable_name_contains:
        return None
    needles = tuple(n.lower() for n in bundle.portable_name_contains)
    suffixes = tuple(s.lower() for s in bundle.portable_suffixes)

    candidates: list[Path] = []
    for root in _portable_roots():
        try:
            for path in _iter_files_shallow(root):
                low = path.name.lower()
                if not any(n in low for n in needles):
                    continue
                if suffixes and any(low.endswith(suf) for suf in suffixes):
                    candidates.append(path)
                    continue
                # Firefox official tarball: .../firefox/firefox
                if (
                    bundle.id == "browser"
                    and path.name == "firefox"
                    and os.access(path, os.X_OK)
                ):
                    candidates.append(path)
        except OSError:
            continue

    if not candidates:
        return None

    def rank(p: Path) -> tuple[int, int]:
        low = p.name.lower()
        app = 0 if low.endswith(".appimage") else 1
        return (app, len(str(p)))

    candidates.sort(key=rank)
    return candidates[0]


def _make_executable(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def _link_portable(bundle: BundleOffer, target: Path) -> Path:
    _make_executable(target)
    dest = _bin_dir() / bundle.link_name
    if dest.is_symlink() or dest.exists():
        dest.unlink()
    dest.symlink_to(target.resolve())
    return dest


def _apt_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


def _apt_install(packages: tuple[str, ...]) -> bool:
    if package_manager() != "apt":
        print("  apt not available on this system.")
        return False
    prefix = _apt_prefix()
    print("  Running apt-get update…")
    code, out, err = run_cmd([*prefix, "apt-get", "update"], timeout=300)
    if code != 0:
        print(f"  apt-get update failed: {(err or out)[:500]}")
        return False
    print(f"  Installing: {' '.join(packages)}")
    code, out, err = run_cmd(
        [*prefix, "apt-get", "install", "-y", "--", *packages],
        timeout=600,
    )
    if code != 0:
        print(f"  apt install failed: {(err or out)[:800]}")
        return False
    print("  Installed.")
    return True


def _bundle_enabled(bundle: BundleOffer, fr: FirstRunConfig) -> bool:
    if bundle.id == "browser":
        return fr.ask_browser
    if bundle.id == "office":
        return fr.ask_office
    if bundle.id == "pdf":
        return fr.ask_pdf
    return True


def run_first_run_setup(
    *,
    host: HostOS,
    fr: FirstRunConfig,
    force: bool = False,
) -> None:
    """Interactive first-run prompts. Safe to call repeatedly; uses saved state."""
    if host != HostOS.LINUX:
        return
    if not fr.enabled and not force:
        return
    if not sys.stdin.isatty() and not force:
        return

    state = _load_state()
    done: dict[str, Any] = dict(state.get("done") or {})
    skipped: dict[str, Any] = dict(state.get("skipped") or {})

    print("")
    print("━━ PicoSoul first-run setup (no AI required) ━━")
    print("Optional apps — default is No. Portable USB bundles are preferred over apt.")
    print("")

    for bundle in BUNDLES:
        if not _bundle_enabled(bundle, fr):
            continue
        if not force and (bundle.id in done or bundle.id in skipped):
            continue

        existing = _already_present(bundle)
        if existing:
            print(f"• {bundle.title}: already available ({existing})")
            done[bundle.id] = {"via": "existing", "path": existing}
            continue

        portable = _find_portable(bundle)
        if portable:
            print(f"• {bundle.title}")
            print(f"  Found portable: {portable}")
            if _ask_yn("  Use this portable copy (symlink into ~/.local/bin)?"):
                try:
                    link = _link_portable(bundle, portable)
                    print(f"  Linked as {link}")
                    done[bundle.id] = {"via": "portable", "path": str(portable)}
                except OSError as exc:
                    print(f"  Failed to link: {exc}")
                continue
            # declined portable — fall through to apt offer

        if bundle.apt_packages and package_manager() == "apt":
            print(f"• {bundle.title}")
            print(f"  Install via apt: {', '.join(bundle.apt_packages)}")
            if _ask_yn("  Download/install from Debian packages now?"):
                if _apt_install(bundle.apt_packages):
                    done[bundle.id] = {"via": "apt", "packages": list(bundle.apt_packages)}
                else:
                    skipped[bundle.id] = {"reason": "apt_failed"}
            else:
                skipped[bundle.id] = {"reason": "declined"}
            continue

        if portable is None and not bundle.apt_packages:
            skipped[bundle.id] = {"reason": "unavailable"}
            continue

        if portable is None:
            print(f"• {bundle.title}: no portable bundle found and apt unavailable — skipped")
            skipped[bundle.id] = {"reason": "unavailable"}

    state["done"] = done
    state["skipped"] = skipped
    _save_state(state)
    print("")
    print("First-run setup finished. (Re-run prompts later with: picosoul-agent --first-run)")
    print("")
