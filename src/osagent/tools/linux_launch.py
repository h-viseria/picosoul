"""Resolve and launch Linux desktop apps (LibreOffice, browsers, editors)."""

from __future__ import annotations

import os
import signal
import shutil
import time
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
    "brave browser": ("brave-browser", "brave"),
    "brave-browser": ("brave-browser", "brave"),
    "picosurf": ("picosurf",),
    "pico surf": ("picosurf",),
    "pico-surf": ("picosurf",),
    "firefox": ("firefox", "firefox-esr"),
    "firefox esr": ("firefox-esr", "firefox"),
    "firefox-esr": ("firefox-esr", "firefox"),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
    "browser": (
        "brave-browser",
        "brave",
        "picosurf",
        "firefox",
        "firefox-esr",
        "chromium",
        "chromium-browser",
    ),
    "web browser": (
        "brave-browser",
        "brave",
        "picosurf",
        "firefox",
        "firefox-esr",
        "chromium",
        "chromium-browser",
    ),
}

# Friendly names → launch_linux_app keys / binaries
_FRIENDLY: dict[str, str] = {
    "libreoffice": "libreoffice",
    "libre office": "libreoffice",
    "office": "libreoffice",
    "writer": "word",
    "libreoffice writer": "word",
    "libreoffice-writer": "word",
    "lowriter": "word",
    "calc": "excel",
    "libreoffice calc": "excel",
    "libreoffice-calc": "excel",
    "localc": "excel",
    "impress": "powerpoint",
    "libreoffice impress": "powerpoint",
    "libreoffice-impress": "powerpoint",
    "loimpress": "powerpoint",
    "files": "pcmanfm",
    "file manager": "pcmanfm",
    "my files": "pcmanfm",
    "pcmanfm": "pcmanfm",
    "terminal": "picosoul-xterm",
    "xterm": "picosoul-xterm",
    "picosoul-xterm": "picosoul-xterm",
    "soffice": "libreoffice",
    "evince": "evince",
    "document viewer": "evince",
    "pdf viewer": "evince",
    "eog": "eog",
    "image viewer": "eog",
    "photo viewer": "eog",
}


def _documents_dir() -> Path:
    """Prefer PicoSoul/XDG Documents, then ~/Documents, then home."""
    try:
        from osagent.home_layout import documents_dir, ensure_home_layout

        ensure_home_layout(quiet=True)
        return documents_dir()
    except Exception:
        pass
    env = (os.environ.get("XDG_DOCUMENTS_DIR") or "").strip().strip('"')
    if env:
        p = Path(env).expanduser()
        if p.is_dir() or _ensure_dir(p):
            return p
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
    key = _FRIENDLY.get(key, key)

    # TUI helpers need their own xterm so they never steal the agent prompt
    tui = _TUI.get(key)
    if tui:
        command, title, label = tui
        return _launch_in_xterm(command, title=title, label=label)

    if key in {"picosoul-xterm", "xterm", "terminal"}:
        term = which("picosoul-xterm") or which("xterm")
        if term:
            return _popen([term], label="terminal")
        return ToolResult(ok=False, message="No terminal found (picosoul-xterm / xterm).")

    if key == "pcmanfm":
        resolved = which("pcmanfm")
        if resolved:
            target_dir = extra[0] if extra else str(Path.home())
            return _popen([resolved, target_dir, *extra[1:]], label="My Files")
        return ToolResult(ok=False, message="File manager not found (pcmanfm).")

    # LibreOffice suite (not Writer/Calc/Impress specifically)
    if key == "libreoffice":
        resolved = which("libreoffice") or which("soffice")
        if resolved:
            return _popen([resolved, *extra], label="LibreOffice")
        return ToolResult(
            ok=False,
            message="LibreOffice not installed. Say: install libreoffice",
            data={"target": raw, "install": "libreoffice"},
        )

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
        return ToolResult(
            ok=False,
            message=(
                f"Browser not found for {raw}. "
                "Install Brave, PicoSurf, or Firefox, then try again."
            ),
            data={"target": raw, "missing": key},
        )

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
                    from osagent.gui_spawn import popen_gui

                    popen_gui(["xdg-open", str(blank)])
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
                message=(
                    f"Opened new {label} document (detached from this terminal)."
                    if new_document
                    else f"Launched {label} (detached from this terminal)."
                ),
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

    # Generic: PATH lookup (friendly remaps, dashed names, then .desktop files)
    seen: set[str] = set()
    for cand in (
        key,
        raw,
        raw.lower(),
        key.replace(" ", "-"),
        raw.replace(" ", "-"),
        key.replace(" ", ""),
        raw.replace(" ", ""),
    ):
        name = (cand or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        resolved = shutil.which(name)
        if resolved:
            return _popen([resolved, *extra], label=name)

    desktop = _launch_from_desktop(key, extra) or _launch_from_desktop(raw, extra)
    if desktop is not None:
        return desktop

    return ToolResult(
        ok=False,
        message=f"Application not found on PATH: {raw}",
        data={"target": raw},
    )


# Interactive helpers: own xterm, detached from the agent TTY
_TUI: dict[str, tuple[str, str, str]] = {
    "settings": ("picosoul-settings", "PicoSoul-Settings", "Settings"),
    "picosoul settings": ("picosoul-settings", "PicoSoul-Settings", "Settings"),
    "picosoul-settings": ("picosoul-settings", "PicoSoul-Settings", "Settings"),
    "llm setup": ("picosoul-setup-llm", "PicoSoul-LLM-setup", "LLM setup"),
    "llm-setup": ("picosoul-setup-llm", "PicoSoul-LLM-setup", "LLM setup"),
    "setup llm": ("picosoul-setup-llm", "PicoSoul-LLM-setup", "LLM setup"),
    "picosoul-setup-llm": ("picosoul-setup-llm", "PicoSoul-LLM-setup", "LLM setup"),
    "default apps": ("picosoul-setup-defaults", "PicoSoul-Default-apps", "Default apps"),
    "defaults setup": ("picosoul-setup-defaults", "PicoSoul-Default-apps", "Default apps"),
    "picosoul-setup-defaults": (
        "picosoul-setup-defaults",
        "PicoSoul-Default-apps",
        "Default apps",
    ),
    "remove apps": ("picosoul-remove-apps", "PicoSoul-Remove-apps", "Remove apps"),
    "picosoul-remove-apps": ("picosoul-remove-apps", "PicoSoul-Remove-apps", "Remove apps"),
    "cloud": ("picosoul-cloud", "Cloud", "Cloud"),
    "picosoul-cloud": ("picosoul-cloud", "Cloud", "Cloud"),
}


def _launch_settings() -> ToolResult:
    """Open PicoSoul Settings in a detached terminal (logs stay off the agent TTY)."""
    return _launch_in_xterm("picosoul-settings", title="PicoSoul-Settings", label="Settings")


def _launch_in_xterm(command: str, *, title: str, label: str) -> ToolResult:
    from osagent.gui_spawn import popen_gui

    resolved = which(command) or command
    term = which("picosoul-xterm") or which("xterm")
    try:
        if term and (which(command) or Path(resolved).is_file()):
            popen_gui(
                [
                    term,
                    "-T",
                    title,
                    "-geometry",
                    "100x32+80+80",
                    "-e",
                    resolved,
                ]
            )
            return ToolResult(
                ok=True,
                message=f"Opened {label} in its own window (detached from this terminal).",
                data={"app": command, "detached": True},
            )
        if command == "picosoul-settings" and os.name != "nt":
            from osagent.settings.core import open_settings_ui

            r = open_settings_ui(open_browser=True)
            return ToolResult(
                ok=bool(r.get("ok")),
                message=str(r.get("message") or "Opened Settings"),
                data=r,
            )
        return ToolResult(
            ok=False,
            message=f"{label} is not available on this system.",
            data={"app": command},
        )
    except OSError as exc:
        return ToolResult(ok=False, message=f"Could not open {label}: {exc}")


def _desktop_dirs() -> list[Path]:
    home = Path.home()
    return [
        home / "Desktop",
        home / ".local" / "share" / "applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
    ]


def _parse_desktop(path: Path) -> tuple[str, list[str], bool] | None:
    """Return (Name, argv, needs_terminal) from a .desktop file."""
    import shlex

    name = path.stem
    exec_line = ""
    needs_term = False
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    in_entry = False
    for raw_ln in text.splitlines():
        ln = raw_ln.strip()
        if ln.startswith("[") and ln.endswith("]"):
            in_entry = ln.lower() == "[desktop entry]"
            continue
        if not in_entry or not ln or ln.startswith("#"):
            continue
        if ln.startswith("Name=") and not ln.startswith("Name["):
            name = ln[5:].strip() or name
        elif ln.startswith("Exec="):
            exec_line = ln[5:].strip()
        elif ln.startswith("Terminal="):
            needs_term = ln.split("=", 1)[1].strip().lower() in {"true", "1", "yes"}
        elif ln.startswith("NoDisplay=") and ln.split("=", 1)[1].strip().lower() == "true":
            return None
        elif ln.startswith("Hidden=") and ln.split("=", 1)[1].strip().lower() == "true":
            return None
    if not exec_line:
        return None
    cleaned = re_desktop_exec(exec_line)
    try:
        argv = shlex.split(cleaned)
    except ValueError:
        argv = cleaned.split()
    argv = [a for a in argv if a]
    if not argv:
        return None
    return name, argv, needs_term


def re_desktop_exec(exec_line: str) -> str:
    import re

    return re.sub(r"%[fFuUdDnNickvm]", "", exec_line).strip()


def _desktop_matches(path: Path, needle: str, parsed_name: str) -> bool:
    key = needle.lower().strip()
    if not key:
        return False
    dashed = key.replace(" ", "-")
    compact = key.replace(" ", "")
    stem = path.stem.lower()
    aliases = {
        stem,
        stem.removeprefix("picosoul-"),
        parsed_name.lower(),
        parsed_name.lower().replace(" ", "-"),
        parsed_name.lower().replace(" ", ""),
    }
    return key in aliases or dashed in aliases or compact in aliases


def _launch_from_desktop(name: str, extra: list[str]) -> ToolResult | None:
    needle = (name or "").strip()
    if not needle:
        return None
    for folder in _desktop_dirs():
        if not folder.is_dir():
            continue
        try:
            files = sorted(folder.glob("*.desktop"))
        except OSError:
            continue
        for desk in files:
            parsed = _parse_desktop(desk)
            if parsed is None:
                continue
            disp, argv, needs_term = parsed
            if not _desktop_matches(desk, needle, disp):
                continue
            cmd = [*argv, *extra]
            if needs_term:
                term = which("picosoul-xterm") or which("xterm")
                if not term:
                    continue
                cmd = [term, "-e", *cmd]
            return _popen(cmd, label=disp)
    return None


_GUI_SHELL_BINS = frozenset(
    {
        "brave",
        "brave-browser",
        "firefox",
        "firefox-esr",
        "picosurf",
        "pico-surf",
        "chromium",
        "chromium-browser",
        "google-chrome",
        "libreoffice",
        "soffice",
        "lowriter",
        "localc",
        "loimpress",
        "vlc",
        "mpv",
        "pcmanfm",
        "evince",
        "eog",
        "xdg-open",
        "picosoul-settings",
        "picosoul-xterm",
        "xterm",
        "picosoul-setup-llm",
        "picosoul-setup-defaults",
        "picosoul-remove-apps",
        "picosoul-cloud",
    }
)


def maybe_launch_gui_shell(command: str) -> ToolResult | None:
    """If bash is just starting a GUI app, launch it detached instead of waiting."""
    import shlex

    raw = (command or "").strip()
    if not raw or any(tok in raw for tok in ("|", "&", ";", ">", "<", "`", "$(", "\n")):
        return None
    try:
        argv = shlex.split(raw)
    except ValueError:
        return None
    if not argv:
        return None
    if argv[0] in {"env", "nohup"}:
        argv = argv[1:]
        while argv and "=" in argv[0] and not argv[0].startswith("-"):
            argv = argv[1:]
    if argv and argv[0] == "picosoul-quiet":
        argv = argv[1:]
    if not argv:
        return None
    base = Path(argv[0]).name.lower()
    if base not in _GUI_SHELL_BINS and not (
        shutil.which(base) and base.endswith(("-browser",))
    ):
        # Still allow friendly names the agent might pass through the shell
        if base not in _FRIENDLY and base not in _TUI and base not in _BROWSER_ALIASES:
            return None
    return launch_linux_app(base, argv[1:])


def _popen(cmd: list[str], *, label: str, message: str | None = None) -> ToolResult:
    try:
        from osagent.gui_spawn import popen_gui

        popen_gui(cmd)
    except OSError as exc:
        return ToolResult(ok=False, message=f"Failed to launch {label}: {exc}")
    return ToolResult(
        ok=True,
        message=message or f"Launched {label} (detached from this terminal).",
        data={"cmd": cmd, "resolved": cmd[0], "detached": True},
    )


_NEVER_CLOSE = {
    "systemd",
    "init",
    "icewm",
    "icewm-session",
    "xorg",
    "x",
    "dbus-daemon",
    "dbus-launch",
    "pipewire",
    "wireplumber",
    "picosoul-agent",
    "osagent",
    "python",
    "python3",
    "python3.11",
    "python3.12",
    "bash",
    "sh",
    "dash",
    "llama-server",
    "llama-cli",
}

_LIBREOFFICE_PROCS = {
    "soffice.bin",
    "soffice",
    "libreoffice",
    "oosplash",
    "lowriter",
    "localc",
    "loimpress",
}


def _close_keys(target: str, seen: set[str] | None = None) -> tuple[str, set[str]]:
    raw = (target or "").strip()
    key = raw.lower().strip()
    key = _FRIENDLY.get(key, key)
    seen = set() if seen is None else seen
    if key in seen:
        return key, set()
    seen.add(key)
    names: set[str] = {key, key.replace(" ", "-"), key.replace(" ", "")}
    path = Path(raw)
    if path.name:
        names.add(path.name.lower())
        names.add(path.stem.lower())

    if key in _BROWSER_ALIASES:
        names.update(n.lower() for n in _BROWSER_ALIASES[key])
        if key in {"brave", "brave browser", "brave-browser"}:
            names.update({"brave", "brave-browser"})
        if "firefox" in key:
            names.update({"firefox", "firefox-esr"})
        if key in {"browser", "web browser"}:
            names.update(
                {
                    "brave",
                    "brave-browser",
                    "picosurf",
                    "firefox",
                    "firefox-esr",
                    "chromium",
                    "chromium-browser",
                }
            )
    if key in _CRAFT:
        names.update(n.lower() for n in _CRAFT[key][0])
    if key in _MEDIA:
        names.update(n.lower() for n in _MEDIA[key][0])
    if key in _OFFICE:
        names.update(n.lower() for n in _OFFICE[key][0])
        if key != "notepad":
            names.update(_LIBREOFFICE_PROCS)
    if key in {"libreoffice", "office"}:
        names.update(_LIBREOFFICE_PROCS)
    if key in {"pcmanfm", "files", "file manager", "my files"}:
        names.add("pcmanfm")
    if key in {"picosoul-xterm", "xterm", "terminal"}:
        names.update({"xterm", "picosoul-xterm"})
    if key in _TUI:
        names.add(_TUI[key][0].split()[0].lower())

    try:
        from osagent.defaults_apps import preferred_launch_target

        remapped = preferred_launch_target(key)
        if remapped and remapped != key:
            _, extra = _close_keys(remapped, seen)
            names.update(extra)
    except Exception:
        pass

    names = {n for n in names if n and n not in _NEVER_CLOSE}
    return key, names


def _iter_user_procs() -> list[tuple[int, str, str, str]]:
    """pid, comm, exe basename, cmdline for processes we can signal."""
    out: list[tuple[int, str, str, str]] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return out
    my_pid = os.getpid()
    parent_pid = os.getppid() if hasattr(os, "getppid") else -1
    uid = os.getuid() if hasattr(os, "getuid") else None
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid <= 1 or pid == my_pid or pid == parent_pid:
            continue
        try:
            if uid is not None:
                st = entry.stat()
                if st.st_uid != uid:
                    continue
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
            try:
                cmdline = (
                    (entry / "cmdline")
                    .read_bytes()
                    .replace(b"\0", b" ")
                    .decode("utf-8", errors="replace")
                    .strip()
                )
            except OSError:
                cmdline = ""
            exe = ""
            try:
                exe = Path(os.readlink(entry / "exe")).name
            except OSError:
                argv0 = cmdline.split(" ", 1)[0] if cmdline else ""
                exe = Path(argv0).name
        except (OSError, ValueError):
            continue
        out.append((pid, comm, exe, cmdline))
    return out


def _proc_tokens(comm: str, exe: str, cmdline: str = "") -> set[str]:
    tokens = {
        (comm or "").lower(),
        (exe or "").lower(),
        Path(exe or "").stem.lower(),
        Path(comm or "").stem.lower(),
    }
    argv0 = (cmdline or "").split(" ", 1)[0]
    if argv0:
        tokens.add(Path(argv0).name.lower())
        tokens.add(Path(argv0).stem.lower())
    tokens.discard("")
    return tokens


def _proc_matches(comm: str, exe: str, names: set[str], cmdline: str = "") -> bool:
    """Match a process to close-target names without short-prefix false positives."""
    tokens = _proc_tokens(comm, exe, cmdline)
    if tokens & names:
        return True
    for token in tokens:
        for name in names:
            if token == name:
                return True
            # Wrapper names: brave-browser vs brave
            if len(name) >= 4 and token.startswith(name):
                return True
            # Linux comm is truncated at 15 chars; only then accept a long prefix
            if len(token) >= 8 and name.startswith(token):
                return True
    return False


def _protected_close_target(comm: str, exe: str, cmdline: str, names: set[str]) -> bool:
    """Keep the agent session alive unless the user named that process."""
    low_cmd = (cmdline or "").lower()
    if "osagent" in low_cmd or "picosoul-agent" in low_cmd:
        return True
    tokens = _proc_tokens(comm, exe, cmdline)
    if tokens & _NEVER_CLOSE and not (tokens & names):
        return True
    return False


def close_linux_app(target: str, *, force: bool = False) -> ToolResult:
    """Find a running desktop app by the same names as launch, then stop it."""
    raw = (target or "").strip()
    if not raw:
        return ToolResult(ok=False, message="No app name given")
    low = raw.lower()
    if low in {"picosoul", "agent", "osagent"} or "picosoul" in low:
        return ToolResult(ok=False, message="Refusing to close PicoSoul itself.")

    key, names = _close_keys(raw)
    if not names or key in _NEVER_CLOSE:
        return ToolResult(ok=False, message=f"Refusing to close {raw}.")

    hits = [
        (pid, comm or exe, cmdline)
        for pid, comm, exe, cmdline in _iter_user_procs()
        if _proc_matches(comm, exe, names, cmdline)
        and not _protected_close_target(comm, exe, cmdline, names)
    ]
    # Never signal ourselves or the agent python process
    safe: list[tuple[int, str]] = []
    for pid, label, cmdline in hits:
        if "osagent" in (cmdline or "") or "picosoul-agent" in (cmdline or ""):
            continue
        safe.append((pid, label))

    if not safe:
        return ToolResult(
            ok=False,
            message=f"{raw} is not running.",
            data={"target": raw, "names": sorted(names)},
        )

    sig = signal.SIGKILL if force else signal.SIGTERM
    closed: list[int] = []
    errors: list[str] = []
    for pid, _label in safe:
        try:
            os.kill(pid, sig)
            closed.append(pid)
        except OSError as exc:
            errors.append(f"{pid}: {exc}")

    if not force:
        time.sleep(0.4)
        still = []
        for pid, label in safe:
            try:
                os.kill(pid, 0)
                still.append((pid, label))
            except OSError:
                pass
        if still:
            for pid, _label in still:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

    label = raw
    msg = f"Closed {label}."
    if errors and not closed:
        return ToolResult(ok=False, message=f"Could not close {label}: {'; '.join(errors)}")
    return ToolResult(
        ok=True,
        message=msg,
        data={"target": raw, "pids": closed, "force": force},
    )
