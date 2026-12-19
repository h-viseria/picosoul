"""Ensure Desktop icons for installed apps + PicoSoul helpers (LLM setup, …)."""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from osagent.tools.linux_exec import run_cmd, which


@dataclass(frozen=True)
class DesktopApp:
    """One launcher that should appear on ~/Desktop when available."""

    id: str
    name: str
    # PATH binaries — any hit means "installed"
    bins: tuple[str, ...]
    # Prefer copying these system .desktop files (keeps vendor icons)
    system_desktops: tuple[str, ...] = ()
    # Fallback Exec= if we synthesize a launcher
    exec_cmd: str | None = None
    icon: str = "application-x-executable"
    categories: str = "Utility;"
    terminal: bool = False
    comment: str = ""
    # Always create even if bins missing (helpers like LLM setup)
    always: bool = False


def _xterm_exec(command: str, title: str) -> str:
    """Launch an interactive helper in a visible xterm (IceWM/pcmanfm need this)."""
    # Avoid spaces in -T title so .desktop Exec= needs no extra quoting
    safe = title.replace(" ", "-")
    # Prefer clipboard-friendly wrapper (Ctrl+Shift+C/V; selectToClipboard)
    term = "picosoul-xterm" if which("picosoul-xterm") else "xterm"
    return (
        f"env LANG=C.UTF-8 LC_ALL=C.UTF-8 {term} "
        f"-T {safe} -geometry 100x32+80+80 -e {command}"
    )


# LibreOffice + ArtCraft + VLC + PDF + helpers
CATALOG: tuple[DesktopApp, ...] = (
    DesktopApp(
        id="libreoffice-writer",
        name="LibreOffice Writer",
        bins=("lowriter", "libreoffice", "soffice"),
        system_desktops=("libreoffice-writer.desktop",),
        exec_cmd="libreoffice --writer",
        icon="libreoffice-writer",
        categories="Office;WordProcessor;",
    ),
    DesktopApp(
        id="libreoffice-calc",
        name="LibreOffice Calc",
        bins=("localc", "libreoffice", "soffice"),
        system_desktops=("libreoffice-calc.desktop",),
        exec_cmd="libreoffice --calc",
        icon="libreoffice-calc",
        categories="Office;Spreadsheet;",
    ),
    DesktopApp(
        id="libreoffice-impress",
        name="LibreOffice Impress",
        bins=("loimpress", "libreoffice", "soffice"),
        system_desktops=("libreoffice-impress.desktop",),
        exec_cmd="libreoffice --impress",
        icon="libreoffice-impress",
        categories="Office;Presentation;",
    ),
    DesktopApp(
        id="wordcraft",
        name="WordCraft",
        bins=("wordcraft",),
        system_desktops=("ai.storyteller.wordcraft.desktop", "wordcraft.desktop"),
        exec_cmd="wordcraft",
        icon="ai.storyteller.wordcraft",
        categories="Office;WordProcessor;",
    ),
    DesktopApp(
        id="gridcraft",
        name="GridCraft",
        bins=("gridcraft",),
        system_desktops=("ai.storyteller.gridcraft.desktop", "gridcraft.desktop"),
        exec_cmd="gridcraft",
        icon="ai.storyteller.gridcraft",
        categories="Office;Spreadsheet;",
    ),
    DesktopApp(
        id="deckcraft",
        name="DeckCraft",
        bins=("deckcraft",),
        system_desktops=("ai.storyteller.deckcraft.desktop", "deckcraft.desktop"),
        exec_cmd="deckcraft",
        icon="ai.storyteller.deckcraft",
        categories="Office;Presentation;",
    ),
    DesktopApp(
        id="photocraft",
        name="PhotoCraft",
        bins=("photocraft",),
        system_desktops=("ai.storyteller.photocraft.desktop", "photocraft.desktop"),
        exec_cmd="photocraft",
        icon="ai.storyteller.photocraft",
        categories="Graphics;2DGraphics;RasterGraphics;",
    ),
    DesktopApp(
        id="pdfcraft",
        name="PdfCraft",
        bins=("pdfcraft",),
        system_desktops=("ai.storyteller.pdfcraft.desktop", "pdfcraft.desktop"),
        exec_cmd="pdfcraft",
        icon="ai.storyteller.pdfcraft",
        categories="Office;Viewer;",
    ),
    DesktopApp(
        id="evince",
        name="Document Viewer",
        bins=("evince",),
        system_desktops=("org.gnome.Evince.desktop", "evince.desktop"),
        exec_cmd="evince",
        icon="evince",
        categories="Office;Viewer;",
    ),
    DesktopApp(
        id="eog",
        name="Image Viewer",
        bins=("eog",),
        system_desktops=("org.gnome.eog.desktop", "eog.desktop"),
        exec_cmd="eog",
        icon="eog",
        categories="Graphics;Viewer;",
    ),
    DesktopApp(
        id="vlc",
        name="VLC media player",
        bins=("vlc",),
        system_desktops=("vlc.desktop", "org.videolan.VLC.desktop"),
        exec_cmd="vlc",
        icon="vlc",
        categories="AudioVideo;Player;",
    ),
    DesktopApp(
        id="firefox",
        name="Firefox",
        bins=("firefox", "firefox-esr"),
        system_desktops=("firefox-esr.desktop", "firefox.desktop"),
        exec_cmd="firefox",
        icon="firefox",
        categories="Network;WebBrowser;",
    ),
    DesktopApp(
        id="brave",
        name="Brave",
        bins=("brave-browser", "brave"),
        system_desktops=("brave-browser.desktop", "brave.desktop"),
        exec_cmd="brave-browser",
        icon="brave-browser",
        categories="Network;WebBrowser;",
    ),
    DesktopApp(
        id="picosurf",
        name="PicoSurf",
        bins=("picosurf",),
        system_desktops=("picosurf.desktop", "PicoSurf.desktop"),
        exec_cmd="picosurf",
        icon="web-browser",
        categories="Network;WebBrowser;",
    ),
    DesktopApp(
        id="my-files",
        name="My Files",
        bins=("pcmanfm", "xdg-open"),
        system_desktops=(),
        exec_cmd="pcmanfm %h",
        icon="user-home",
        categories="System;FileManager;Core;",
        terminal=False,
        comment="Home — Downloads, Documents, Photos, Videos, Personal",
        always=True,
    ),
    DesktopApp(
        id="cloud",
        name="Cloud",
        bins=("picosoul-cloud", "rclone", "pcmanfm"),
        system_desktops=(),
        exec_cmd=_xterm_exec("picosoul-cloud", "Cloud"),
        icon="folder-remote",
        categories="Network;FileManager;FileTransfer;",
        terminal=False,
        comment="Google Drive for this session only (sign-in → browse/edit; cleared on reboot)",
        always=True,
    ),
    DesktopApp(
        id="settings",
        name="Settings",
        bins=("picosoul-settings", "xterm"),
        system_desktops=(),
        exec_cmd=_xterm_exec("picosoul-settings", "PicoSoul-Settings"),
        icon="preferences-system",
        categories="Settings;System;",
        terminal=False,
        comment="PicoSoul Settings — LLM, default apps, desktop",
        always=True,
    ),
    DesktopApp(
        id="llm-setup",
        name="LLM setup",
        bins=("picosoul-setup-llm", "picosoul-settings", "xterm"),
        system_desktops=(),
        exec_cmd=_xterm_exec("picosoul-setup-llm", "PicoSoul-LLM-setup"),
        icon="utilities-terminal",
        categories="Settings;System;",
        terminal=False,
        comment="Configure local or cloud LLM",
        always=True,
    ),
    DesktopApp(
        id="defaults-setup",
        name="Default apps",
        bins=("picosoul-setup-defaults", "picosoul-agent", "xterm"),
        system_desktops=(),
        exec_cmd=_xterm_exec("picosoul-setup-defaults", "PicoSoul-Default-apps"),
        icon="preferences-desktop-default-applications",
        categories="Settings;System;",
        terminal=False,
        comment="Choose LibreOffice / ArtCraft / VLC / PhotoCraft defaults",
        always=True,
    ),
    DesktopApp(
        id="remove-apps",
        name="Remove apps",
        bins=("picosoul-remove-apps", "picosoul-agent", "xterm"),
        system_desktops=(),
        exec_cmd=_xterm_exec("picosoul-remove-apps", "PicoSoul-Remove-apps"),
        icon="application-x-executable",
        categories="Settings;System;",
        terminal=False,
        comment="Uninstall Brave / LibreOffice / VLC / PDF / photo (no AI)",
        always=True,
    ),
)


def desktop_dir() -> Path:
    for key in ("XDG_DESKTOP_DIR",):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            p = Path(raw).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            return p
    ud = Path.home() / ".config" / "user-dirs.dirs"
    if ud.is_file():
        try:
            for ln in ud.read_text(encoding="utf-8", errors="replace").splitlines():
                if ln.startswith("XDG_DESKTOP_DIR="):
                    val = (
                        ln.split("=", 1)[1]
                        .strip()
                        .strip('"')
                        .replace("$HOME", str(Path.home()))
                    )
                    p = Path(val)
                    p.mkdir(parents=True, exist_ok=True)
                    return p
        except OSError:
            pass
    p = Path.home() / "Desktop"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _applications_dirs() -> list[Path]:
    return [
        Path.home() / ".local" / "share" / "applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
        Path.home() / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
    ]


def _find_system_desktop(names: tuple[str, ...]) -> Path | None:
    for name in names:
        for root in _applications_dirs():
            cand = root / name
            if cand.is_file():
                return cand
    return None


def _bin_on_disk(name: str) -> bool:
    if which(name):
        return True
    for prefix in ("/usr/local/bin", "/usr/bin", str(Path.home() / ".local/bin")):
        if (Path(prefix) / name).is_file():
            return True
    return False


def _app_available(app: DesktopApp) -> bool:
    if app.always:
        if app.exec_cmd and _bin_on_disk(app.exec_cmd.split()[0]):
            return True
        if any(_bin_on_disk(b) for b in app.bins):
            return True
        # Helpers shipped on the ISO — still place the icon
        return app.id in {
            "settings",
            "llm-setup",
            "defaults-setup",
            "remove-apps",
            "my-files",
            "cloud",
        }

    # Prefer component .desktop (Writer vs Calc vs Impress)
    if app.system_desktops and _find_system_desktop(app.system_desktops) is not None:
        return True

    dedicated = {"lowriter", "localc", "loimpress", "wordcraft", "gridcraft", "deckcraft",
                 "photocraft", "pdfcraft", "vlc", "evince", "eog", "firefox", "firefox-esr",
                 "brave-browser", "brave", "picosurf"}
    if any(_bin_on_disk(b) for b in app.bins if b in dedicated):
        return True
    # Generic bins without a component desktop (e.g. only `libreoffice`) — skip suite fan-out
    return False


def _chmod_exec(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def _trust_desktop(path: Path) -> None:
    if which("gio"):
        run_cmd(["gio", "set", str(path), "metadata::trusted", "true"], timeout=5)


def _write_launcher(app: DesktopApp, dest: Path) -> Path:
    exec_line = app.exec_cmd or (app.bins[0] if app.bins else app.id)
    # Prefer absolute path when possible
    first = exec_line.split()[0]
    resolved = which(first)
    if resolved:
        rest = exec_line.split()[1:]
        exec_line = " ".join([resolved, *rest])
    if " " in exec_line and not exec_line.startswith('"'):
        # Quote binary only when path has spaces
        parts = exec_line.split(None, 1)
        if " " in parts[0]:
            exec_line = f'"{parts[0]}"' + (f" {parts[1]}" if len(parts) > 1 else "")

    comment = app.comment or f"PicoSoul — {app.name}"
    body = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            f"Name={app.name}",
            f"Comment={comment}",
            f"Exec={exec_line}",
            f"Icon={app.icon}",
            f"Terminal={'true' if app.terminal else 'false'}",
            f"Categories={app.categories}",
            "StartupNotify=true",
            "",
        ]
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(body, encoding="utf-8")
    _chmod_exec(dest)
    _trust_desktop(dest)
    return dest


def _install_one(app: DesktopApp) -> Path | None:
    if not _app_available(app):
        return None

    desk = desktop_dir()
    apps_menu = Path.home() / ".local" / "share" / "applications"
    fname = f"picosoul-{app.id}.desktop"

    # Prefer vendor .desktop (icons/MIME) copied to Desktop + menu
    src = _find_system_desktop(app.system_desktops)
    written: Path | None = None
    if src is not None and not app.always:
        for folder in (desk, apps_menu):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / fname
                # Rewrite Name if needed but keep Exec/Icon from vendor
                text = src.read_text(encoding="utf-8", errors="replace")
                # Ensure Name= is friendly
                lines = []
                saw_name = False
                quiet = which("picosoul-quiet")
                browser_ids = {"brave", "firefox", "picosurf"}
                for ln in text.splitlines():
                    if ln.startswith("Name=") and not ln.startswith("Name["):
                        lines.append(f"Name={app.name}")
                        saw_name = True
                    elif (
                        quiet
                        and app.id in browser_ids
                        and ln.startswith("Exec=")
                        and "picosoul-quiet" not in ln
                    ):
                        lines.append("Exec=" + quiet + " " + ln[5:])
                    else:
                        lines.append(ln)
                if not saw_name:
                    lines.insert(1, f"Name={app.name}")
                dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
                _chmod_exec(dest)
                _trust_desktop(dest)
                written = dest if folder == desk else written or dest
            except OSError:
                continue
        return written

    # Synthesize
    for folder in (desk, apps_menu):
        try:
            dest = _write_launcher(app, folder / fname)
            if folder == desk:
                written = dest
        except OSError:
            continue
    return written


def sync_desktop_icons(*, quiet: bool = False) -> list[Path]:
    """
    Create/update Desktop + applications-menu icons for every installed catalog app
    and always-on helpers (LLM setup, Default apps).
    """
    if os.name == "nt":
        return []
    try:
        from osagent.home_layout import ensure_home_layout

        ensure_home_layout(quiet=True)
    except Exception:
        pass
    created: list[Path] = []
    for app in CATALOG:
        path = _install_one(app)
        if path is not None:
            created.append(path)
            if not quiet:
                print(f"  Desktop icon: {path.name} ({app.name})")
    # Refresh menu cache if possible
    if which("update-desktop-database"):
        run_cmd(
            [
                "update-desktop-database",
                str(Path.home() / ".local" / "share" / "applications"),
            ],
            timeout=15,
        )
    return created


def ensure_llm_setup_icon() -> Path | None:
    """Force the LLM setup desktop launcher."""
    for app in CATALOG:
        if app.id == "llm-setup":
            return _install_one(app)
    return None
