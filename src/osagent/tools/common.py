"""Cross-platform tools available on every host."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

from osagent.tools.base import ConfirmLevel, Tool, ToolResult


def build_tools() -> list[Tool]:
    return [
        Tool(
            id="system.info",
            description="Return OS name, version, machine, and user home path.",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_system_info,
        ),
        Tool(
            id="files.open_path",
            description="Open a file or folder with the OS default handler.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or relative path"},
                },
                "required": ["path"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_open_path,
        ),
        Tool(
            id="files.open_place",
            description=(
                "Open a PicoSoul home place in the file manager: "
                "home|downloads|documents|photos|videos|personal|desktop. "
                "Use for 'open my files', 'open downloads', 'file manager'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "place": {
                        "type": "string",
                        "description": "home, downloads, documents, photos, videos, personal, desktop",
                        "default": "home",
                    },
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_open_place,
        ),
        Tool(
            id="files.open_recent",
            description=(
                "Find the most recently modified document(s) of a type "
                "(ppt/ppts, xls/xlsx, doc/docx, pdf, images, …) under Desktop/"
                "Documents/Downloads. open=true (default) opens the newest in "
                "the right app; open=false only lists them; open_folder=true "
                "opens the parent folder of the newest (not the file). Use for "
                "'open last ppt', 'open folder of ppt last updated', "
                "'find last updated ppts', 'show newest excels'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "description": "ppt, ppts, powerpoint, excel, xlsx, word, docx, pdf, …",
                    },
                    "extension": {
                        "type": "string",
                        "description": "Optional raw extension without dot, e.g. pptx",
                    },
                    "app": {
                        "type": "string",
                        "description": "Optional app override (powerpoint, excel, word, notepad)",
                    },
                    "open": {
                        "type": "boolean",
                        "description": "If false, list newest matches only (default true)",
                        "default": True,
                    },
                    "open_folder": {
                        "type": "boolean",
                        "description": (
                            "If true, open the containing folder of the newest "
                            "match instead of the file (Explorer)"
                        ),
                        "default": False,
                    },
                    "count": {
                        "type": "integer",
                        "description": "How many newest to list when open=false (default 5)",
                        "default": 5,
                    },
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_open_recent,
        ),
        Tool(
            id="files.open_named",
            description=(
                "Search user folders for files by name AND type, then either "
                "LIST matches (find/search) or OPEN the best one (open/view). "
                "Kinds: image(s), photo(s), pdf(s), ppt/ppts/powerpoint, "
                "excel/excels/spreadsheet(s), word/doc(s), text/txt, video(s), "
                "music/mp3, csv. Examples: 'find aayushi images', "
                "'find budget excels', 'open q3 ppt', 'find notes text files'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Name fragment, e.g. aayushi or budget",
                    },
                    "kind": {
                        "type": "string",
                        "description": "image, excel, ppt, pdf, text, video, …",
                    },
                    "extension": {"type": "string"},
                    "app": {
                        "type": "string",
                        "description": "Optional: paint, excel, word, powerpoint, notepad",
                    },
                    "open": {
                        "type": "boolean",
                        "description": "true=open best match; false=list all matches",
                        "default": True,
                    },
                },
                "required": ["query"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_open_named,
        ),
        Tool(
            id="files.list_dir",
            description="List entries in a directory (names only, capped).",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path"},
                    "limit": {"type": "integer", "description": "Max entries", "default": 50},
                },
                "required": ["path"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_list_dir,
        ),
        Tool(
            id="files.create_file",
            description="Create a text file with optional content.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string", "default": ""},
                },
                "required": ["path"],
            },
            confirm=ConfirmLevel.ASK,
            handler=_create_file,
        ),
        Tool(
            id="files.delete_path",
            description="Delete a file (not directories). Requires confirmation.",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            confirm=ConfirmLevel.DESTRUCTIVE,
            handler=_delete_file,
        ),
        Tool(
            id="web.open",
            description=(
                "Open a URL or website in the browser only (no page text returned). "
                "Use when the user wants to *see* a site. For answering questions "
                "from the live web (prices, news, facts) use web.fetch instead. "
                "Not for launching desktop apps — use app.launch for those."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL or site, e.g. https://google.com or google.com",
                    },
                    "browser": {
                        "type": "string",
                        "description": "Optional: chrome, edge, or firefox (default: system browser)",
                    },
                },
                "required": ["url"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_web_open,
        ),
        Tool(
            id="web.search",
            description=(
                "Open a web search in the browser (user reads results). "
                "Does not return search text to the LLM. For a spoken/typed "
                "answer from the web use web.fetch with query=."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "engine": {
                        "type": "string",
                        "description": "google (default) or bing",
                    },
                    "browser": {"type": "string"},
                },
                "required": ["query"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_web_search,
        ),
        Tool(
            id="web.fetch",
            description=(
                "Fetch live web page or search-result text for the LLM to answer from. "
                "Use for current prices (gold, FX), news, sports scores, 'what is the "
                "latest…', comparisons, research, or any fact that needs the internet. Prefer query= for "
                "lookups; use url= when a specific page is known. "
                "NEVER use linux.shell.run with curl/wget/grep for this."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Natural-language lookup, e.g. '24K gold rate per gram AED'",
                    },
                    "url": {
                        "type": "string",
                        "description": "Optional direct https URL to fetch",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "Max plain-text chars to return (default 10000)",
                    },
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_web_fetch,
        ),
        Tool(
            id="app.find",
            description=(
                "Search Desktop/Downloads/Start Menu/Program Files for an .exe "
                "or shortcut by name (fuzzy; handles typos like gnucache→gnucash). "
                "Use when launch failed or user says 'find/look for … executable'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "App name fragment"},
                    "desktop_only": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "default": 8},
                },
                "required": ["query"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_find_app,
        ),
        Tool(
            id="settings.open",
            description=(
                "Open the PicoSoul Settings HTML page (LLM, default apps, desktop). "
                "Use for 'open settings', 'settings page', 'configure LLM in UI'."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_settings_open,
        ),
        Tool(
            id="settings.set_llm",
            description=(
                "Configure LLM via settings backend. provider=local|api|anthropic. "
                "local preset=qwen25-1.5b|qwen25-0.5b|llama32-1b|qwen35-4b. "
                "api preset=gemini|groq|openrouter|openai + api_key. "
                "anthropic preset=claude-sonnet-4-5|claude-sonnet-4-0|"
                "claude-opus-4-1|claude-haiku-4-5 + api_key."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "provider": {"type": "string"},
                    "preset": {"type": "string"},
                    "api_key": {"type": "string"},
                    "base_url": {"type": "string"},
                    "model": {"type": "string"},
                },
                "required": ["provider"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_settings_set_llm,
        ),
        Tool(
            id="settings.set_voice",
            description=(
                "Configure Voice STT. provider=local|cloud. "
                "Local Moonshine local_model=tiny_streaming|small_streaming|medium_streaming. "
                "Cloud preset=groq|openrouter|gemini|custom + api_key. "
                "Keys are retained per cloud preset when switching."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "provider": {"type": "string"},
                    "preset": {"type": "string"},
                    "local_model": {"type": "string"},
                    "api_key": {"type": "string"},
                    "base_url": {"type": "string"},
                    "model": {"type": "string"},
                },
                "required": ["provider"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_settings_set_voice,
        ),
        Tool(
            id="settings.set_wallpaper",
            description="Set desktop wallpaper path, or solid_only=true for brand blue.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "solid_only": {"type": "boolean", "default": False},
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_settings_set_wallpaper,
        ),
        Tool(
            id="apps.defaults",
            description=(
                "Show or edit preferred default apps for file types: documents "
                "(LibreOffice Writer vs WordCraft/ArtCraft), spreadsheets "
                "(Calc vs GridCraft), presentations (Impress vs DeckCraft), "
                "PDF (Evince vs PdfCraft), photos (PhotoCraft), audio/video (VLC). "
                "action=show|edit|set|apply. For set: category= + app=."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "show | edit | set | apply",
                        "default": "show",
                    },
                    "category": {
                        "type": "string",
                        "description": (
                            "documents|spreadsheets|presentations|pdf|photos|audio|video"
                        ),
                    },
                    "app": {
                        "type": "string",
                        "description": "Choice id or label (libreoffice-calc, vlc, photocraft…)",
                    },
                    "apply": {
                        "type": "boolean",
                        "description": "Also write xdg-mime defaults (Linux)",
                        "default": True,
                    },
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_apps_defaults,
        ),
        Tool(
            id="app.launch",
            description=(
                "Launch a desktop application by name or path. Resolves aliases "
                "(brave, libreoffice, writer, excel, settings, …) then PATH / "
                ".desktop files. Apps start detached so their logs stay off "
                "the agent terminal. Do NOT use for websites/URLs — use web.open."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": (
                            "App name, typo-tolerant fragment, or full .exe path"
                        ),
                    },
                    "args": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional arguments",
                    },
                    "new_document": {
                        "type": "boolean",
                        "description": "Open a new blank document in office apps",
                        "default": False,
                    },
                },
                "required": ["target"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_launch_app,
        ),
        Tool(
            id="app.close",
            description=(
                "Close a running desktop application by the same names as app.launch "
                "(brave, vlc, writer, libreoffice, …). Asks for confirmation, then "
                "stops the matching process. Use for 'close brave' / 'quit vlc'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "App name or alias, same as app.launch target",
                    },
                    "name": {
                        "type": "string",
                        "description": "Alias of target (Windows process name)",
                    },
                    "force": {"type": "boolean", "default": False},
                },
            },
            confirm=ConfirmLevel.DESTRUCTIVE,
            confirm_prompt="Close {target}? [y/N] ",
            handler=_close_app,
        ),
    ]


def _system_info(_args: dict) -> ToolResult:
    home = str(Path.home())
    data = {
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "home": home,
        "cwd": os.getcwd(),
    }
    return ToolResult(
        ok=True,
        message=(
            f"{data['system']} {data['release']} ({data['machine']}) | "
            f"home={home} | cwd={data['cwd']}"
        ),
        data=data,
    )


def _apps_defaults(args: dict) -> ToolResult:
    from osagent.defaults_apps import tool_handler

    return tool_handler(args)


def _settings_open(_args: dict) -> ToolResult:
    if platform.system() == "Linux":
        from osagent.tools.linux_launch import launch_linux_app

        return launch_linux_app("settings")
    from osagent.settings.core import open_settings_ui

    r = open_settings_ui(open_browser=True)
    return ToolResult(ok=bool(r.get("ok")), message=str(r.get("message") or ""), data=r)


def _settings_set_llm(args: dict) -> ToolResult:
    from osagent.settings.core import set_llm

    r = set_llm(args)
    return ToolResult(ok=bool(r.get("ok")), message=str(r.get("message") or ""), data=r)


def _settings_set_voice(args: dict) -> ToolResult:
    from osagent.settings.core import set_voice

    r = set_voice(args)
    return ToolResult(ok=bool(r.get("ok")), message=str(r.get("message") or ""), data=r)


def _settings_set_wallpaper(args: dict) -> ToolResult:
    from osagent.settings.core import set_wallpaper

    r = set_wallpaper(
        str(args.get("path") or "") or None,
        solid_only=bool(args.get("solid_only")),
    )
    return ToolResult(ok=bool(r.get("ok")), message=str(r.get("message") or ""), data=r)


def _open_path(args: dict) -> ToolResult:
    path = Path(args["path"]).expanduser()
    if not path.exists():
        return ToolResult(ok=False, message=f"Path not found: {path}")
    if platform.system() == "Windows":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", str(path)])
    else:
        from osagent.gui_spawn import popen_gui

        popen_gui(["xdg-open", str(path)])
    return ToolResult(ok=True, message=f"Opened {path}")


def _open_place(args: dict) -> ToolResult:
    """Open home / Downloads / Documents / … in the file manager."""
    place = str(args.get("place") or "home").strip().lower()
    aliases = {
        "home": "home",
        "my files": "home",
        "myfiles": "home",
        "files": "home",
        "file manager": "home",
        "downloads": "downloads",
        "download": "downloads",
        "documents": "documents",
        "docs": "documents",
        "photos": "photos",
        "pictures": "photos",
        "images": "photos",
        "videos": "videos",
        "movies": "videos",
        "personal": "personal",
        "desktop": "desktop",
    }
    key = aliases.get(place, place)
    try:
        from osagent.home_layout import (
            documents_dir,
            downloads_dir,
            ensure_home_layout,
            home,
            personal_dir,
            photos_dir,
            videos_dir,
        )

        ensure_home_layout(quiet=True)
        mapping = {
            "home": home(),
            "downloads": downloads_dir(),
            "documents": documents_dir(),
            "photos": photos_dir(),
            "videos": videos_dir(),
            "personal": personal_dir(),
            "desktop": home() / "Desktop",
        }
        target = mapping.get(key)
        if target is None:
            return ToolResult(
                ok=False,
                message=f"Unknown place {place!r}. Use home/downloads/documents/photos/videos/personal.",
            )
        target.mkdir(parents=True, exist_ok=True)
    except Exception:
        # Fallback without home_layout
        h = Path.home()
        mapping = {
            "home": h,
            "downloads": h / "Downloads",
            "documents": h / "Documents",
            "photos": h / "Photos",
            "videos": h / "Videos",
            "personal": h / "Personal",
            "desktop": h / "Desktop",
        }
        target = mapping.get(key, h)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    # Prefer pcmanfm on Linux so we always land on the place (not a stale window)
    if platform.system() == "Linux" and shutil.which("pcmanfm"):
        try:
            from osagent.gui_spawn import popen_gui

            popen_gui(["pcmanfm", str(target)])
            return ToolResult(ok=True, message=f"Opened {target}", data={"path": str(target)})
        except OSError:
            pass
    from osagent.tools.recent_open import open_folder_path

    return open_folder_path(target)


def _open_recent(args: dict) -> ToolResult:
    from osagent.tools.recent_open import open_most_recent

    open_flag = args.get("open")
    open_it = True if open_flag is None else bool(open_flag)
    open_folder = bool(args.get("open_folder"))
    if open_folder:
        open_it = True
    count = int(args.get("count") or (1 if open_it else 5))
    return open_most_recent(
        kind=str(args.get("kind") or "").strip() or None,
        extension=str(args.get("extension") or "").strip() or None,
        app=str(args.get("app") or "").strip() or None,
        open_it=open_it,
        open_folder=open_folder,
        count=count,
    )


def _open_named(args: dict) -> ToolResult:
    from osagent.tools.recent_open import open_named_file

    open_flag = args.get("open")
    if open_flag is None:
        open_it = True
    else:
        open_it = bool(open_flag)
    return open_named_file(
        query=str(args.get("query") or "").strip(),
        kind=str(args.get("kind") or "").strip() or None,
        extension=str(args.get("extension") or "").strip() or None,
        app=str(args.get("app") or "").strip() or None,
        open_it=open_it,
    )


def _list_dir(args: dict) -> ToolResult:
    path = Path(args["path"]).expanduser()
    limit = int(args.get("limit") or 50)
    if not path.is_dir():
        return ToolResult(ok=False, message=f"Not a directory: {path}")
    names = sorted(p.name for p in path.iterdir())
    truncated = names[:limit]
    return ToolResult(
        ok=True,
        message=f"{len(truncated)} of {len(names)} entries",
        data={"entries": truncated, "total": len(names)},
    )


def _create_file(args: dict) -> ToolResult:
    path = Path(args["path"]).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = args.get("content") or ""
    path.write_text(str(content), encoding="utf-8")
    return ToolResult(ok=True, message=f"Created {path}")


def _delete_file(args: dict) -> ToolResult:
    path = Path(args["path"]).expanduser()
    if not path.is_file():
        return ToolResult(ok=False, message=f"Not a file: {path}")
    path.unlink()
    return ToolResult(ok=True, message=f"Deleted {path}")


def _find_app(args: dict) -> ToolResult:
    from osagent.tools.win_launch import find_apps

    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult(ok=False, message="app.find needs query=")
    desktop_only = bool(args.get("desktop_only"))
    limit = max(1, min(int(args.get("limit") or 8), 20))
    hits = find_apps(query, limit=limit, desktop_only=desktop_only, min_score=0.6)
    if not hits:
        where = "Desktop" if desktop_only else "Desktop/Downloads/Start Menu/Program Files"
        return ToolResult(
            ok=False,
            message=f"No executables matching '{query}' under {where}",
            data={"query": query, "candidates": []},
        )
    top = hits[0]
    names = ", ".join(f"{h['name']} ({h['score']})" for h in hits[:5])
    return ToolResult(
        ok=True,
        message=f"Best match: {top['name']} — also: {names}" if len(hits) > 1 else f"Found {top['name']}",
        data={"query": query, "best": top, "candidates": hits},
    )


def _web_open(args: dict) -> ToolResult:
    from osagent.tools.web_open import open_url

    return open_url(str(args["url"]), browser=args.get("browser"))


def _web_search(args: dict) -> ToolResult:
    from osagent.tools.web_open import bing_search_url, google_search_url, open_url

    query = str(args["query"]).strip()
    if not query:
        return ToolResult(ok=False, message="Empty search query")
    engine = str(args.get("engine") or "google").lower()
    url = bing_search_url(query) if engine == "bing" else google_search_url(query)
    return open_url(url, browser=args.get("browser"))


def _web_fetch(args: dict) -> ToolResult:
    from osagent.tools.web_open import fetch_web

    url = args.get("url")
    query = args.get("query")
    max_chars = args.get("max_chars")
    kwargs: dict = {}
    if url:
        kwargs["url"] = str(url)
    if query:
        kwargs["query"] = str(query)
    if max_chars is not None:
        try:
            kwargs["max_chars"] = int(max_chars)
        except (TypeError, ValueError):
            pass
    return fetch_web(**kwargs)


def _close_app(args: dict) -> ToolResult:
    target = str(args.get("target") or args.get("name") or args.get("app") or "").strip()
    if not target:
        return ToolResult(
            ok=False,
            message="app.close needs target= (e.g. brave, vlc, writer).",
        )
    force = bool(args.get("force"))
    if platform.system() == "Windows":
        from osagent.tools.app_extra import close_windows_app

        return close_windows_app(target, force=force)
    if platform.system() == "Linux":
        from osagent.tools.linux_launch import close_linux_app

        return close_linux_app(target, force=force)
    return ToolResult(ok=False, message=f"app.close is not supported on {platform.system()}")


def _launch_app(args: dict) -> ToolResult:
    target = str(args.get("target") or args.get("app") or args.get("name") or "").strip()
    if not target:
        return ToolResult(
            ok=False,
            message=(
                "app.launch needs target= (e.g. excel, word, notepad, chrome). "
                "For a new spreadsheet say 'open new excel file'."
            ),
        )
    extra = [str(a) for a in (args.get("args") or [])]

    # Guard: websites must not go through app launch
    from osagent.tools.web_open import looks_like_url, open_url, resolve_open_target

    classified = resolve_open_target(target)
    if classified and classified.get("kind") in {"url", "search"}:
        return open_url(
            str(classified["url"]),
            browser=classified.get("browser") or args.get("browser"),
        )
    if looks_like_url(target):
        return open_url(target)

    # Map file-type shorthand the model sometimes sends as target
    from osagent.tools.win_launch import FILE_TYPE_APPS

    mapped = FILE_TYPE_APPS.get(target.lower())
    if mapped:
        target = mapped

    new_document = bool(args.get("new_document"))

    if platform.system() == "Windows":
        from osagent.tools.win_launch import launch_windows_app

        return launch_windows_app(target, extra)

    if platform.system() == "Linux":
        from osagent.tools.linux_launch import launch_linux_app

        return launch_linux_app(target, extra, new_document=new_document)

    # macOS: require resolvable binary on PATH or absolute path
    path = Path(target).expanduser()
    cmd: list[str]
    if path.is_file():
        cmd = [str(path), *extra]
    else:
        resolved = shutil.which(target)
        if not resolved:
            return ToolResult(
                ok=False,
                message=f"Application not found on PATH: {target}",
                data={"target": target},
            )
        cmd = [resolved, *extra]
    try:
        from osagent.gui_spawn import popen_gui

        popen_gui(cmd)
    except OSError as exc:
        return ToolResult(ok=False, message=f"Failed to launch {target}: {exc}")
    return ToolResult(ok=True, message=f"Launched {cmd[0]}")
