"""Resolve and launch Linux desktop apps (LibreOffice, browsers, editors)."""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from osagent.tools.base import ToolResult
from osagent.tools.linux_exec import which

# Friendly Office / editor names → (bin candidates, libreoffice --flag, apt hint)
_OFFICE: dict[str, tuple[tuple[str, ...], str | None, str]] = {
    "excel": (("localc", "libreoffice", "soffice"), "--calc", "libreoffice-calc"),
    "word": (("lowriter", "libreoffice", "soffice"), "--writer", "libreoffice-writer"),
    "powerpoint": (
        ("loimpress", "libreoffice", "soffice"),
        "--impress",
        "libreoffice-impress",
    ),
    "notepad": (("mousepad", "xed", "gedit", "kate", "leafpad", "nano"), None, "mousepad"),
}

# ArtCraft Crafting Apps (https://getartcraft.com/apps)
_CRAFT: dict[str, tuple[tuple[str, ...], str]] = {
    "wordcraft": (("wordcraft",), "WordCraft"),
    "gridcraft": (("gridcraft",), "GridCraft"),
    "deckcraft": (("deckcraft",), "DeckCraft"),
    "photocraft": (("photocraft",), "PhotoCraft"),
    "pdfcraft": (("pdfcraft",), "PdfCraft"),
    "lightcraft": (("lightcraft",), "LightCraft"),
}

_MEDIA: dict[str, tuple[tuple[str, ...], str, str]] = {
    "vlc": (("vlc",), "VLC", "vlc"),
    "mpv": (("mpv",), "mpv", "mpv"),
}

_BROWSER_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
    "google chrome": ("google-chrome", "google-chrome-stable", "chromium"),
    "brave": ("brave-browser", "brave"),
    "picosurf": ("picosurf",),
    "pico surf": ("picosurf",),
    "firefox": ("firefox", "firefox-esr"),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
}


def _documents_dir() -> Path:
    """Prefer XDG Documents, then ~/Documents, then home."""
    env = (os.environ.get("XDG_DOCUMENTS_DIR") or "").strip().strip('"')
    if env:
        p = Path(env).expanduser()
        if p.is_dir() or _ensure_dir(p):
            return p
    # user-dirs.dirs
    cfg = Path.home() / ".config" / "user-dirs.dirs"
    if cfg.is_file():
        try:
            for ln in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
                if ln.startswith("XDG_DOCUMENTS_DIR="):
                    val = ln.split("=", 1)[1].strip().strip('"').replace("$HOME", str(Path.home()))
                    p = Path(val)
                    if p.is_dir() or _ensure_dir(p):
                        return p
        except OSError:
            pass
    docs = Path.home() / "Documents"
    if docs.is_dir() or _ensure_dir(docs):
        return docs
    return Path.home()


def _ensure_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def _create_blank_text() -> Path | None:
    dest = _documents_dir() / f"Untitled-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
    try:
        dest.write_text("", encoding="utf-8")
        return dest
    except OSError:
        return None


def launch_linux_app(
    target: str,
    args: list[str] | None = None,
    *,
    new_document: bool = False,
) -> ToolResult:
    """Launch a Linux app by friendly name or binary. Honours default-app prefs."""
    raw = (target or "").strip()
    extra = list(args or [])
    if not raw:
        return ToolResult(ok=False, message="No app name given")

    key = raw.lower().strip()

    # Remap office/media kinds through user prefs (LibreOffice vs ArtCraft, VLC, …)
    if key in {
        "excel",
        "word",
        "powerpoint",
        "pdf",
        "image",
        "photo",
        "picture",
        "audio",
        "music",
        "video",
        "movie",
    }:
        try:
            from osagent.defaults_apps import preferred_launch_target

            remapped = preferred_launch_target(key)
            if remapped:
                key = remapped
        except Exception:
            pass

    # Path / PATH binary first
    path = Path(raw).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return _popen([str(path), *extra], label=path.name)

    # Browsers
    if key in _BROWSER_ALIASES:
        for cand in _BROWSER_ALIASES[key]:
            resolved = which(cand)
            if resolved:
                return _popen([resolved, *extra], label=cand)

    # ArtCraft apps
    if key in _CRAFT:
        bins, label = _CRAFT[key]
        for cand in bins:
            resolved = which(cand)
            if resolved:
                return _popen(
                    [resolved, *extra],
                    label=label,
                    message=(
                        f"Opened new {label} document" if new_document else f"Launched {label}"
                    ),
                )
        return ToolResult(
            ok=False,
            message=(
                f"{label} (ArtCraft) not found on PATH. "
                "Install from https://getartcraft.com/apps or ArtCraft Launcher, "
                "then say 'edit default apps' if you want it as the default."
            ),
            data={"target": raw, "missing": key, "hint": "https://getartcraft.com/apps"},
        )

    # VLC / mpv
    if key in _MEDIA:
        bins, label, apt_pkg = _MEDIA[key]
        for cand in bins:
            resolved = which(cand)
            if resolved:
                return _popen([resolved, *extra], label=label)
        return ToolResult(
            ok=False,
            message=f"{label} not found. Install with: sudo apt install {apt_pkg}",
            data={"target": raw, "install": apt_pkg},
        )

    # Office / notepad
    if key in _OFFICE:
        bins, flag, apt_pkg = _OFFICE[key]
        if key == "notepad":
            blank = _create_blank_text() if new_document else None
            for cand in bins:
                resolved = which(cand)
                if resolved:
                    cmd = [resolved]
                    if blank is not None:
                        cmd.append(str(blank))
                    cmd.extend(extra)
                    return _popen(
                        cmd,
                        label=cand,
                        message=(
                            f"Opened new text file in {cand}: {blank.name}"
                            if blank is not None
                            else f"Launched {cand}"
                        ),
                    )
            if blank is not None:
                try:
                    subprocess.Popen(["xdg-open", str(blank)])
                    return ToolResult(
                        ok=True,
                        message=f"Opened new text file: {blank}",
                        data={"path": str(blank), "method": "xdg-open"},
                    )
                except OSError as exc:
                    return ToolResult(ok=False, message=f"Could not open text file: {exc}")
            return ToolResult(
                ok=False,
                message=(
                    "No text editor found. Install one with: "
                    f"sudo apt install {apt_pkg}"
                ),
                data={"target": raw, "install": apt_pkg},
            )

        # LibreOffice Calc / Writer / Impress
        for cand in bins:
            resolved = which(cand)
            if not resolved:
                continue
            cmd = [resolved]
            # localc/lowriter/loimpress need no flag; libreoffice/soffice need --calc etc.
            base = Path(resolved).name.lower()
            if flag and base in {"libreoffice", "soffice", "soffice.bin"}:
                cmd.append(flag)
            cmd.extend(extra)
            label = {
                "excel": "LibreOffice Calc",
                "word": "LibreOffice Writer",
                "powerpoint": "LibreOffice Impress",
            }.get(key, cand)
            return _popen(
                cmd,
                label=label,
                message=f"Opened new {label} document" if new_document else f"Launched {label}",
            )

        return ToolResult(
            ok=False,
            message=(
                f"LibreOffice not installed (needed for {key}). "
                f"Install with: sudo apt install {apt_pkg}\n"
                "Ask PicoSoul: install libreoffice  "
                "(retries/repairs apt/dpkg up to 10×), or: "
                "sudo apt install libreoffice-writer libreoffice-calc libreoffice-impress"
            ),
            data={"target": raw, "install": apt_pkg, "missing": "libreoffice"},
        )

    # Generic: PATH lookup (also try dashed names)
    for cand in (raw, raw.replace(" ", "-"), raw.replace(" ", "")):
        resolved = shutil.which(cand)
        if resolved:
            return _popen([resolved, *extra], label=cand)

    return ToolResult(
        ok=False,
        message=f"Application not found on PATH: {raw}",
        data={"target": raw},
    )


def _popen(cmd: list[str], *, label: str, message: str | None = None) -> ToolResult:
    try:
        subprocess.Popen(cmd, shell=False)
    except OSError as exc:
        return ToolResult(ok=False, message=f"Failed to launch {label}: {exc}")
    return ToolResult(
        ok=True,
        message=message or f"Launched {label}",
        data={"cmd": cmd, "resolved": cmd[0]},
    )
