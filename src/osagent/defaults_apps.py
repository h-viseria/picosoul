"""Preferred default apps per file category (LibreOffice / ArtCraft / VLC / …).

Stored in writable_state_dir()/default_apps.json. On Linux, choices can also be
applied via xdg-mime so double-click and xdg-open follow the same preference.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from osagent.paths import writable_state_dir

STATE_NAME = "default_apps.json"


@dataclass(frozen=True)
class AppChoice:
    id: str
    label: str
    # PATH binaries / AppImage names to detect install
    bins: tuple[str, ...]
    # .desktop basenames for xdg-mime (tried in order)
    desktops: tuple[str, ...]
    # apt packages (optional install hint)
    apt: tuple[str, ...] = ()
    # download / docs hint when not on apt
    hint: str = ""


@dataclass(frozen=True)
class Category:
    id: str
    label: str
    # Spoken aliases → this category
    aliases: tuple[str, ...]
    # Preferred agent launch key (excel/word/powerpoint/notepad/vlc/photocraft/…)
    launch_keys: tuple[str, ...]
    # MIME types to set via xdg-mime
    mimes: tuple[str, ...]
    choices: tuple[AppChoice, ...]
    # Built-in default choice id when nothing saved
    default_choice: str


# --- Catalog -----------------------------------------------------------------

_LO_WRITER = AppChoice(
    id="libreoffice-writer",
    label="LibreOffice Writer",
    bins=("lowriter", "libreoffice", "soffice"),
    desktops=("libreoffice-writer.desktop",),
    apt=("libreoffice-writer",),
)
_WORDCRAFT = AppChoice(
    id="wordcraft",
    label="WordCraft (ArtCraft)",
    bins=("wordcraft",),
    desktops=(
        "ai.storyteller.wordcraft.desktop",
        "wordcraft.desktop",
    ),
    hint="Install from https://getartcraft.com/apps (WordCraft)",
)
_LO_CALC = AppChoice(
    id="libreoffice-calc",
    label="LibreOffice Calc",
    bins=("localc", "libreoffice", "soffice"),
    desktops=("libreoffice-calc.desktop",),
    apt=("libreoffice-calc",),
)
_GRIDCRAFT = AppChoice(
    id="gridcraft",
    label="GridCraft (ArtCraft)",
    bins=("gridcraft",),
    desktops=("ai.storyteller.gridcraft.desktop", "gridcraft.desktop"),
    hint="Install from https://getartcraft.com/apps (GridCraft)",
)
_LO_IMPRESS = AppChoice(
    id="libreoffice-impress",
    label="LibreOffice Impress",
    bins=("loimpress", "libreoffice", "soffice"),
    desktops=("libreoffice-impress.desktop",),
    apt=("libreoffice-impress",),
)
_DECKCRAFT = AppChoice(
    id="deckcraft",
    label="DeckCraft (ArtCraft)",
    bins=("deckcraft",),
    desktops=("ai.storyteller.deckcraft.desktop", "deckcraft.desktop"),
    hint="Install from https://getartcraft.com/apps (DeckCraft)",
)
_EVINCE = AppChoice(
    id="evince",
    label="Evince (PDF)",
    bins=("evince",),
    desktops=("org.gnome.Evince.desktop", "evince.desktop"),
    apt=("evince",),
)
_PDFCRAFT = AppChoice(
    id="pdfcraft",
    label="PdfCraft (ArtCraft)",
    bins=("pdfcraft",),
    desktops=("ai.storyteller.pdfcraft.desktop", "pdfcraft.desktop"),
    hint="Install from https://getartcraft.com/apps (PdfCraft)",
)
_PHOTOCRAFT = AppChoice(
    id="photocraft",
    label="PhotoCraft (ArtCraft)",
    bins=("photocraft",),
    desktops=("ai.storyteller.photocraft.desktop", "photocraft.desktop"),
    hint="Install from https://getartcraft.com/apps (PhotoCraft)",
)
_EOG = AppChoice(
    id="eog",
    label="Eye of GNOME",
    bins=("eog",),
    desktops=("org.gnome.eog.desktop", "eog.desktop"),
    apt=("eog",),
)
_RISTRETTO = AppChoice(
    id="ristretto",
    label="Ristretto",
    bins=("ristretto",),
    desktops=("ristretto.desktop",),
    apt=("ristretto",),
)
_VLC = AppChoice(
    id="vlc",
    label="VLC media player",
    bins=("vlc",),
    desktops=("vlc.desktop", "org.videolan.VLC.desktop"),
    apt=("vlc",),
)
_MPV = AppChoice(
    id="mpv",
    label="mpv",
    bins=("mpv",),
    desktops=("mpv.desktop",),
    apt=("mpv",),
)
_SYSTEM = AppChoice(
    id="system",
    label="System default (xdg-open)",
    bins=(),
    desktops=(),
)

CATEGORIES: tuple[Category, ...] = (
    Category(
        id="documents",
        label="Documents (Word / DOC / DOCX / ODT)",
        aliases=("document", "documents", "word", "doc", "docx", "odt", "writer"),
        launch_keys=("word", "doc", "docx"),
        mimes=(
            "application/vnd.oasis.opendocument.text",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/rtf",
        ),
        choices=(_LO_WRITER, _WORDCRAFT, _SYSTEM),
        default_choice="libreoffice-writer",
    ),
    Category(
        id="spreadsheets",
        label="Spreadsheets (Excel / XLS / XLSX / ODS)",
        aliases=(
            "spreadsheet",
            "spreadsheets",
            "excel",
            "xls",
            "xlsx",
            "ods",
            "calc",
            "workbook",
        ),
        launch_keys=("excel", "xls", "xlsx", "spreadsheet", "workbook"),
        mimes=(
            "application/vnd.oasis.opendocument.spreadsheet",
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "text/csv",
        ),
        choices=(_LO_CALC, _GRIDCRAFT, _SYSTEM),
        default_choice="libreoffice-calc",
    ),
    Category(
        id="presentations",
        label="Presentations (PowerPoint / PPT / PPTX / ODP)",
        aliases=(
            "presentation",
            "presentations",
            "powerpoint",
            "ppt",
            "pptx",
            "odp",
            "impress",
            "deck",
        ),
        launch_keys=("powerpoint", "ppt", "pptx", "presentation"),
        mimes=(
            "application/vnd.oasis.opendocument.presentation",
            "application/vnd.ms-powerpoint",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        choices=(_LO_IMPRESS, _DECKCRAFT, _SYSTEM),
        default_choice="libreoffice-impress",
    ),
    Category(
        id="pdf",
        label="PDF",
        aliases=("pdf", "pdfs"),
        launch_keys=("pdf",),
        mimes=("application/pdf",),
        choices=(_EVINCE, _PDFCRAFT, _SYSTEM),
        default_choice="evince",
    ),
    Category(
        id="photos",
        label="Photos / images",
        aliases=(
            "photo",
            "photos",
            "image",
            "images",
            "picture",
            "pictures",
            "jpg",
            "jpeg",
            "png",
        ),
        launch_keys=("image", "photo", "picture", "jpg", "png"),
        mimes=(
            "image/jpeg",
            "image/png",
            "image/gif",
            "image/webp",
            "image/bmp",
            "image/tiff",
            "image/x-photoshop",
            "image/vnd.adobe.photoshop",
        ),
        choices=(_PHOTOCRAFT, _EOG, _RISTRETTO, _SYSTEM),
        default_choice="photocraft",
    ),
    Category(
        id="audio",
        label="Sound / audio",
        aliases=("audio", "sound", "music", "mp3", "wav", "flac"),
        launch_keys=("audio", "music", "mp3", "song"),
        mimes=(
            "audio/mpeg",
            "audio/x-wav",
            "audio/wav",
            "audio/flac",
            "audio/ogg",
            "audio/mp4",
            "audio/x-m4a",
        ),
        choices=(_VLC, _MPV, _SYSTEM),
        default_choice="vlc",
    ),
    Category(
        id="video",
        label="Video",
        aliases=("video", "videos", "movie", "movies", "mp4", "mkv"),
        launch_keys=("video", "movie", "mp4"),
        mimes=(
            "video/mp4",
            "video/x-matroska",
            "video/webm",
            "video/x-msvideo",
            "video/quicktime",
            "video/mpeg",
        ),
        choices=(_VLC, _MPV, _SYSTEM),
        default_choice="vlc",
    ),
)

_BY_ID = {c.id: c for c in CATEGORIES}


def _state_path() -> Path:
    return writable_state_dir() / STATE_NAME


def load_prefs() -> dict[str, str]:
    """category_id → choice_id"""
    path = _state_path()
    if not path.is_file():
        return {c.id: c.default_choice for c in CATEGORIES}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {c.id: c.default_choice for c in CATEGORIES}
    prefs = dict(raw.get("categories") or {})
    out: dict[str, str] = {}
    for cat in CATEGORIES:
        choice = str(prefs.get(cat.id) or cat.default_choice)
        if choice not in {ch.id for ch in cat.choices}:
            choice = cat.default_choice
        out[cat.id] = choice
    return out


def save_prefs(prefs: dict[str, str]) -> Path:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "categories": {c.id: prefs.get(c.id, c.default_choice) for c in CATEGORIES},
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def category_for_alias(text: str) -> Category | None:
    t = (text or "").strip().lower()
    if not t:
        return None
    if t in _BY_ID:
        return _BY_ID[t]
    for cat in CATEGORIES:
        if t in cat.aliases or t == cat.id:
            return cat
    return None


def choice_by_id(cat: Category, choice_id: str) -> AppChoice | None:
    for ch in cat.choices:
        if ch.id == choice_id:
            return ch
    return None


def choice_installed(choice: AppChoice) -> bool:
    if choice.id == "system":
        return True
    for b in choice.bins:
        if shutil.which(b):
            return True
    # AppImage / portable under ~/Applications or portable dir
    home = Path.home()
    needles = tuple(b.lower() for b in choice.bins)
    for root in (
        home / "Applications",
        home / ".local" / "bin",
        Path("/var/lib/picosoul/portable"),
        Path(os.environ.get("PICOSOUL_PORTABLE_DIR") or ""),
    ):
        if not root or not root.is_dir():
            continue
        try:
            for p in root.iterdir():
                name = p.name.lower()
                if any(n in name for n in needles):
                    return True
        except OSError:
            continue
    return False


def resolve_desktop(choice: AppChoice) -> str | None:
    roots = [
        Path.home() / ".local" / "share" / "applications",
        Path("/usr/share/applications"),
        Path("/usr/local/share/applications"),
    ]
    for desk in choice.desktops:
        for root in roots:
            if (root / desk).is_file():
                return desk
    # Still return first desktop id — xdg-mime may resolve via PATH helpers
    return choice.desktops[0] if choice.desktops else None


def preferred_launch_target(kind_or_app: str) -> str | None:
    """
    Map spoken kind / app alias → concrete launch target honouring prefs.
    Returns None to mean 'use OS default / xdg-open'.
    """
    key = (kind_or_app or "").strip().lower()
    if not key:
        return None
    prefs = load_prefs()
    for cat in CATEGORIES:
        if key in cat.launch_keys or key in cat.aliases or key == cat.id:
            choice_id = prefs.get(cat.id, cat.default_choice)
            ch = choice_by_id(cat, choice_id)
            if not ch or ch.id == "system":
                return None
            # Map choice → agent launch name
            if ch.id.startswith("libreoffice-"):
                return {
                    "libreoffice-writer": "word",
                    "libreoffice-calc": "excel",
                    "libreoffice-impress": "powerpoint",
                }.get(ch.id, "libreoffice")
            return ch.id  # wordcraft, gridcraft, photocraft, vlc, …
    return None


def apply_xdg_defaults(prefs: dict[str, str] | None = None) -> list[str]:
    """Apply MIME defaults with xdg-mime. Returns log lines."""
    prefs = prefs or load_prefs()
    lines: list[str] = []
    xdg = shutil.which("xdg-mime")
    if not xdg:
        lines.append("xdg-mime not found — prefs saved for the agent only")
        return lines
    for cat in CATEGORIES:
        choice_id = prefs.get(cat.id, cat.default_choice)
        ch = choice_by_id(cat, choice_id)
        if not ch or ch.id == "system" or not ch.desktops:
            lines.append(f"{cat.id}: left as system default")
            continue
        desk = resolve_desktop(ch)
        if not desk:
            lines.append(f"{cat.id}: no .desktop for {ch.label}")
            continue
        ok = 0
        for mime in cat.mimes:
            try:
                r = subprocess.run(
                    [xdg, "default", desk, mime],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if r.returncode == 0:
                    ok += 1
            except (OSError, subprocess.TimeoutExpired):
                pass
        lines.append(f"{cat.id}: {ch.label} ({ok}/{len(cat.mimes)} MIME types -> {desk})")
    return lines


def format_status(prefs: dict[str, str] | None = None) -> str:
    prefs = prefs or load_prefs()
    rows: list[str] = []
    rows.append("Default apps for file types:")
    for i, cat in enumerate(CATEGORIES, 1):
        choice_id = prefs.get(cat.id, cat.default_choice)
        ch = choice_by_id(cat, choice_id) or choice_by_id(cat, cat.default_choice)
        assert ch is not None
        inst = "installed" if choice_installed(ch) else "NOT installed"
        if ch.id == "system":
            inst = "—"
        rows.append(f"  {i}. {cat.label}")
        rows.append(f"      -> {ch.label}  [{inst}]")
        alts = ", ".join(
            f"{j}:{c.label}" + ("" if choice_installed(c) or c.id == "system" else "*")
            for j, c in enumerate(cat.choices, 1)
        )
        rows.append(f"      options: {alts}")
    rows.append("")
    rows.append("  * = not detected on PATH yet")
    rows.append(f"  Saved in: {_state_path()}")
    rows.append("  Say 'edit default apps' or run: picosoul-setup-defaults")
    return "\n".join(rows)


def set_category(category: str, choice: str, *, apply: bool = True) -> tuple[bool, str]:
    cat = category_for_alias(category)
    if not cat:
        return False, f"Unknown category: {category}. Try: documents, spreadsheets, photos, audio, video, pdf"
    prefs = load_prefs()
    # Accept choice by id, label fragment, or 1-based index
    picked: AppChoice | None = None
    raw = (choice or "").strip().lower()
    if raw.isdigit():
        idx = int(raw) - 1
        if 0 <= idx < len(cat.choices):
            picked = cat.choices[idx]
    if picked is None:
        for ch in cat.choices:
            if raw == ch.id or raw in ch.label.lower() or raw in ch.id:
                picked = ch
                break
    if picked is None:
        opts = ", ".join(f"{i}={c.id}" for i, c in enumerate(cat.choices, 1))
        return False, f"Unknown choice {choice!r} for {cat.id}. Options: {opts}"
    prefs[cat.id] = picked.id
    path = save_prefs(prefs)
    msg = f"Set {cat.id} -> {picked.label} (saved {path})"
    if not choice_installed(picked) and picked.id != "system":
        if picked.apt:
            msg += f"\n  Not installed yet. Hint: sudo apt install {' '.join(picked.apt)}"
        elif picked.hint:
            msg += f"\n  Not installed yet. {picked.hint}"
    if apply and os.name != "nt":
        logs = apply_xdg_defaults(prefs)
        msg += "\n" + "\n".join(logs)
    return True, msg


def interactive_setup() -> None:
    """TTY wizard to view/edit defaults (also used by picosoul-setup-defaults)."""
    import sys

    prefs = load_prefs()
    print("")
    print("━━ PicoSoul default apps ━━")
    print(format_status(prefs))
    print("")
    if not sys.stdin.isatty():
        print("(non-interactive — showing only)")
        return

    def ask(prompt: str) -> str:
        try:
            return input(prompt).strip()
        except EOFError:
            return ""

    while True:
        ans = ask("Edit a category number (1–7), 'a' apply MIME now, or Enter to finish: ")
        if not ans:
            break
        if ans.lower() in {"a", "apply"}:
            for line in apply_xdg_defaults(prefs):
                print(" ", line)
            continue
        if not ans.isdigit():
            print("  Enter a number, 'a', or blank.")
            continue
        idx = int(ans) - 1
        if idx < 0 or idx >= len(CATEGORIES):
            print("  Out of range.")
            continue
        cat = CATEGORIES[idx]
        print(f"\n  {cat.label}")
        for j, ch in enumerate(cat.choices, 1):
            mark = "*" if choice_installed(ch) or ch.id == "system" else " "
            cur = "  << current" if prefs.get(cat.id) == ch.id else ""
            print(f"    {j}) [{mark}] {ch.label}{cur}")
        pick = ask("  Choose option number: ")
        if not pick.isdigit():
            continue
        j = int(pick) - 1
        if j < 0 or j >= len(cat.choices):
            continue
        prefs[cat.id] = cat.choices[j].id
        save_prefs(prefs)
        print(f"  -> {cat.choices[j].label}")
        if not choice_installed(cat.choices[j]) and cat.choices[j].id != "system":
            ch = cat.choices[j]
            if ch.apt:
                print(f"    Install: sudo apt install {' '.join(ch.apt)}")
            elif ch.hint:
                print(f"    {ch.hint}")

    save_prefs(prefs)
    apply = ask("Apply as system MIME defaults now (xdg-mime)? [Y/n]: ")
    if apply.lower() not in {"n", "no"}:
        for line in apply_xdg_defaults(prefs):
            print(" ", line)
    try:
        from osagent.desktop_icons import sync_desktop_icons

        print("Refreshing Desktop icons for installed apps…")
        sync_desktop_icons(quiet=False)
    except Exception:
        pass
    print(f"Saved: {_state_path()}")
    print("")


def tool_handler(args: dict[str, Any]) -> Any:
    """Used by apps.defaults tool."""
    from osagent.tools.base import ToolResult

    action = str(args.get("action") or "show").strip().lower()
    if action in {"show", "list", "status", "see"}:
        return ToolResult(ok=True, message=format_status(), data={"prefs": load_prefs()})
    if action in {"edit", "setup", "configure", "wizard"}:
        interactive_setup()
        return ToolResult(ok=True, message=format_status(), data={"prefs": load_prefs()})
    if action in {"set", "change"}:
        ok, msg = set_category(
            str(args.get("category") or ""),
            str(args.get("app") or args.get("choice") or ""),
            apply=bool(args.get("apply", True)),
        )
        return ToolResult(ok=ok, message=msg, data={"prefs": load_prefs()})
    if action in {"apply", "xdg"}:
        lines = apply_xdg_defaults()
        return ToolResult(ok=True, message="\n".join(lines), data={"prefs": load_prefs()})
    return ToolResult(
        ok=False,
        message="action= show | edit | set | apply  (set needs category= and app=)",
    )
