"""Simple PicoSoul home layout — hide Linux path complexity from users.

Creates a fixed starter set under $HOME and points XDG dirs at them so
browsers / LibreOffice / the file manager land in familiar places.

System/agent runtime (GGUF, llama-server, .deb cache) stays under
/var/lib/picosoul — not in Downloads.
"""

from __future__ import annotations

import os
from pathlib import Path

# User-facing folders (created on login / first-run)
HOME_FOLDERS: tuple[str, ...] = (
    "Desktop",
    "Downloads",
    "Documents",
    "Photos",
    "Videos",
    "Personal",
    "Music",
)

# XDG → folder name under $HOME (Photos maps to XDG Pictures)
_XDG_MAP: dict[str, str] = {
    "XDG_DESKTOP_DIR": "Desktop",
    "XDG_DOWNLOAD_DIR": "Downloads",
    "XDG_DOCUMENTS_DIR": "Documents",
    "XDG_PICTURES_DIR": "Photos",
    "XDG_VIDEOS_DIR": "Videos",
    "XDG_MUSIC_DIR": "Music",
    "XDG_TEMPLATES_DIR": "Templates",
    "XDG_PUBLICSHARE_DIR": "Public",
}


def home() -> Path:
    return Path.home()


def downloads_dir() -> Path:
    """User downloads (browser / 'save this') — never system/agent caches."""
    return _xdg_or("XDG_DOWNLOAD_DIR", "Downloads")


def documents_dir() -> Path:
    return _xdg_or("XDG_DOCUMENTS_DIR", "Documents")


def photos_dir() -> Path:
    return _xdg_or("XDG_PICTURES_DIR", "Photos")


def videos_dir() -> Path:
    return _xdg_or("XDG_VIDEOS_DIR", "Videos")


def personal_dir() -> Path:
    p = home() / "Personal"
    p.mkdir(parents=True, exist_ok=True)
    return p


def user_search_roots() -> list[Path]:
    """Folders the agent should search for 'my files' (not /var /mnt)."""
    roots: list[Path] = []
    for name in (
        "Desktop",
        "Downloads",
        "Documents",
        "Photos",
        "Videos",
        "Personal",
        "Music",
        "Pictures",  # legacy if present
    ):
        p = home() / name
        if p.is_dir():
            roots.append(p)
    return roots or [home()]


def _xdg_or(env_key: str, folder: str) -> Path:
    raw = (os.environ.get(env_key) or "").strip().strip('"')
    if raw:
        p = Path(raw).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p
    # user-dirs.dirs
    cfg = home() / ".config" / "user-dirs.dirs"
    if cfg.is_file():
        try:
            for ln in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
                if ln.startswith(f"{env_key}="):
                    val = (
                        ln.split("=", 1)[1]
                        .strip()
                        .strip('"')
                        .replace("$HOME", str(home()))
                    )
                    p = Path(val)
                    p.mkdir(parents=True, exist_ok=True)
                    return p
        except OSError:
            pass
    p = home() / folder
    p.mkdir(parents=True, exist_ok=True)
    return p


def ensure_home_layout(*, quiet: bool = True) -> list[Path]:
    """
    Create starter folders, write user-dirs.dirs, pcmanfm prefs, My Files launcher.
    Idempotent — safe on every login.
    """
    # Skip on native Windows hosts (PicoSoul live is Linux). Allow override for tests.
    if os.name == "nt" and not (os.environ.get("PICOSOUL_FORCE_HOME_LAYOUT") or "").strip():
        return []
    h = home()
    created: list[Path] = []
    for name in HOME_FOLDERS:
        p = h / name
        try:
            p.mkdir(parents=True, exist_ok=True)
            created.append(p)
        except OSError:
            continue
    # Optional extras referenced by XDG
    for name in ("Templates", "Public"):
        try:
            (h / name).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    _write_user_dirs(h)
    _write_pcmanfm_config(h)
    _write_my_files_launcher(h)
    _export_env()

    if not quiet:
        print(f"  Home folders ready under {h}")
        for name in HOME_FOLDERS:
            print(f"    • {name}/")
    return created


def _write_user_dirs(h: Path) -> None:
    cfg_dir = h / ".config"
    try:
        cfg_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    # Stop xdg-user-dirs-update from renaming Photos → Pictures
    conf = cfg_dir / "user-dirs.conf"
    try:
        conf.write_text("enabled=False\n", encoding="utf-8")
    except OSError:
        pass
    lines = [
        "# Written by PicoSoul — keep user files under $HOME",
        "# (system caches stay in /var/lib/picosoul)",
    ]
    for key, folder in _XDG_MAP.items():
        lines.append(f'{key}="$HOME/{folder}"')
    lines.append("")
    try:
        (cfg_dir / "user-dirs.dirs").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


def _write_pcmanfm_config(h: Path) -> None:
    """Prefer opening the file manager on $HOME; hide mount spam on desktop."""
    d = h / ".config" / "pcmanfm" / "default"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    conf = d / "pcmanfm.conf"
    text = (
        "[config]\n"
        "bm_open_method=0\n"
        "su_cmd=gksu %s\n"
        "terminal=picosoul-xterm\n"
        "archiver=file-roller\n"
        "\n"
        "[volume]\n"
        "mount_on_startup=0\n"
        "mount_removable=1\n"
        "autorun=0\n"
        "\n"
        "[ui]\n"
        "always_show_tabs=0\n"
        "max_tab_chars=32\n"
        "win_width=800\n"
        "win_height=560\n"
        "splitter_pos=180\n"
        "view_mode=icon\n"
        "show_hidden=0\n"
        "show_thumbnails=1\n"
        "\n"
    )
    try:
        # Only write if missing or still a PicoSoul stub — don't clobber heavy user edits
        if not conf.is_file() or "PicoSoul" in conf.read_text(
            encoding="utf-8", errors="replace"
        ) or conf.stat().st_size < 40:
            conf.write_text("# PicoSoul\n" + text, encoding="utf-8")
    except OSError:
        pass

    # Desktop icons: keep mounts/trash off so home stays clean
    desk = d / "desktop-items-0.conf"
    wall = "/usr/share/picosoul/wallpaper.png"
    desk_text = (
        "[*]\n"
        "wallpaper_mode=stretch\n"
        "wallpaper_common=1\n"
        f"wallpaper={wall}\n"
        "desktop_bg=#1565c0\n"
        "desktop_fg=#ffffff\n"
        "desktop_shadow=#0d47a1\n"
        "show_documents=0\n"
        "show_trash=0\n"
        "show_mounts=0\n"
    )
    try:
        # Always refresh wallpaper flags; mounts stay hidden
        desk.write_text(desk_text, encoding="utf-8")
    except OSError:
        pass


def _write_my_files_launcher(h: Path) -> None:
    desk = h / "Desktop"
    apps = h / ".local" / "share" / "applications"
    try:
        desk.mkdir(parents=True, exist_ok=True)
        apps.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    body = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=My Files\n"
        "Comment=Home — Downloads, Documents, Photos, Videos, Personal\n"
        "Exec=pcmanfm %h\n"
        "Icon=user-home\n"
        "Terminal=false\n"
        "Categories=System;FileManager;Core;\n"
        "StartupNotify=true\n"
    )
    for dest in (desk / "picosoul-my-files.desktop", apps / "picosoul-my-files.desktop"):
        try:
            dest.write_text(body, encoding="utf-8")
            dest.chmod(dest.stat().st_mode | 0o111)
        except OSError:
            pass


def _export_env() -> None:
    """Set process env so child apps (browser, LO) see the layout immediately."""
    h = str(home())
    for key, folder in _XDG_MAP.items():
        os.environ[key] = f"{h}/{folder}"


def open_home_in_file_manager() -> Path:
    """Ensure layout, then return $HOME for the file manager."""
    ensure_home_layout(quiet=True)
    return home()
