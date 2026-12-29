"""Hand live web questions to PicoSurf's Research mode."""

from __future__ import annotations

import os
import shutil
import sys
import urllib.parse
from pathlib import Path

from osagent.tools.base import ToolResult

# Written into PicoSurf builds that accept --research.
_HOOK_MARKER = b"picosurf-research-hook-v1"
_support_cache: dict[tuple[str, int, int], bool] = {}


def on_picosoul_os() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    if Path("/etc/picosoul").is_dir():
        return True
    try:
        release = Path("/etc/os-release").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in release.splitlines():
        key, _, value = line.strip().partition("=")
        if key in {"NAME", "PRETTY_NAME", "ID"} and value.strip().strip('"').lower() == "picosoul":
            return True
    return False


def _find_binary() -> str | None:
    found = shutil.which("picosurf")
    if found:
        return found
    for candidate in ("/usr/bin/picosurf", "/usr/local/bin/picosurf", "/usr/bin/PicoSurf"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _supports_hook(binary: str) -> bool:
    try:
        stat = os.stat(binary)
        key = (binary, stat.st_mtime_ns, stat.st_size)
        if key in _support_cache:
            return _support_cache[key]
        supported = False
        tail = b""
        with open(binary, "rb") as handle:
            while chunk := handle.read(1 << 20):
                if _HOOK_MARKER in tail + chunk:
                    supported = True
                    break
                tail = chunk[-len(_HOOK_MARKER):]
    except OSError:
        return False
    _support_cache[key] = supported
    return supported


def research_binary() -> str | None:
    """Path to a PicoSurf that can take research requests, if one is installed."""
    if not on_picosoul_os():
        return None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    binary = _find_binary()
    if not binary:
        return None
    if binary.startswith("/usr/bin/") and Path("/usr/share/picosurf/research-hook").is_file():
        return binary
    return binary if _supports_hook(binary) else None


def _search_page_query(url: str) -> str:
    """Query from a search-engine results URL, or empty for any other page."""
    try:
        parsed = urllib.parse.urlparse(url if "://" in url else f"https://{url}")
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    engines = ("duckduckgo.com", "google.com", "bing.com", "search.brave.com")
    if not any(host == name or host.endswith(f".{name}") for name in engines):
        return ""
    values = urllib.parse.parse_qs(parsed.query).get("q") or [""]
    return values[0].strip()


def research_query(args: dict) -> str:
    """The query to research for a web.fetch call, or empty to keep the direct fetch."""
    url = str(args.get("url") or "").strip()
    query = str(args.get("query") or "").strip()
    if url:
        page_query = _search_page_query(url)
        if not page_query:
            return ""
        query = query or page_query
    return " ".join(query.split())[:1000]


def open_research(binary: str, query: str) -> ToolResult:
    from osagent.gui_spawn import popen_gui
    from osagent.tools.web_open import _repair_linux_browser_env

    _repair_linux_browser_env()
    try:
        popen_gui([binary, f"--research={query}"])
    except OSError as exc:
        return ToolResult(ok=False, message=f"Could not open PicoSurf: {exc}")
    return ToolResult(
        ok=True,
        message=f"Opened PicoSurf in Research mode for “{query}”. The report will appear there.",
        data={"picosurf_research": True, "query": query},
    )
