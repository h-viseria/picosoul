"""Open URLs / web searches in a browser; fetch page text for LLM Q&A."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

from osagent.tools.base import ToolResult

_FETCH_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 PicoSoulAgent/1.0"
)

def _load_site_aliases() -> dict[str, str]:
    try:
        from osagent.agent.web_destinations import site_home_aliases

        aliases = site_home_aliases()
    except Exception:
        aliases = {}
    # Extra mail/web apps not in search destinations
    aliases.update(
        {
            "gmail": "https://mail.google.com",
            "outlook web": "https://outlook.live.com",
            "outlook.com": "https://outlook.live.com",
            "google search": "https://www.google.com",
        }
    )
    return aliases


SITE_ALIASES: dict[str, str] = _load_site_aliases()

_BROWSER_ALIASES = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "msedge": "edge",
    "firefox": "firefox",
    "mozilla firefox": "firefox",
    "brave": "brave",
    "picosurf": "picosurf",
    "pico surf": "picosurf",
}

# domain.tld or www.domain.tld with optional path/query
_DOMAIN_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
    r"(?:[/:?#]\S*)?$",
    re.I,
)


def looks_like_url(text: str) -> bool:
    t = (text or "").strip().strip('"').rstrip(".,)")
    if not t:
        return False
    if re.match(r"^https?://", t, re.I):
        return True
    return bool(_DOMAIN_RE.match(t))


def normalize_url(text: str) -> str:
    t = (text or "").strip().strip('"').rstrip(".,)")
    key = t.lower()
    if key in SITE_ALIASES:
        return SITE_ALIASES[key]
    if re.match(r"^https?://", t, re.I):
        return t
    if looks_like_url(t):
        return "https://" + t.lstrip("/")
    return t


def google_search_url(query: str) -> str:
    q = urllib.parse.quote_plus((query or "").strip())
    return f"https://www.google.com/search?q={q}"


def bing_search_url(query: str) -> str:
    q = urllib.parse.quote_plus((query or "").strip())
    return f"https://www.bing.com/search?q={q}"


def youtube_search_url(query: str, *, channels_only: bool = False) -> str:
    """YouTube results page (optionally filtered to Channels)."""
    q = urllib.parse.quote_plus((query or "").strip())
    if channels_only:
        # sp=EgIQAg%3D%3D → Type: Channel
        return f"https://www.youtube.com/results?search_query={q}&sp=EgIQAg%3D%3D"
    return f"https://www.youtube.com/results?search_query={q}"


def youtube_handle_url(handle: str) -> str:
    h = (handle or "").strip().lstrip("@")
    return f"https://www.youtube.com/@{urllib.parse.quote(h)}"


def parse_youtube_open(text: str) -> dict[str, Any] | None:
    """
    Detect 'open <name> channel on youtube', 'play X on youtube', etc.
    Returns {url, query, mode: search|channel_search|handle|url} or None.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    lower = raw.lower()
    if "youtube" not in lower:
        return None

    # Prefer quoted query from original casing
    quoted = re.search(r'["“](.+?)["”]|\'(.+?)\'', raw)
    quoted_q = (quoted.group(1) or quoted.group(2) or "").strip() if quoted else ""

    # Direct youtube URL already
    m = re.search(r"(https?://(?:www\.)?youtube\.com/\S+|youtube\.com/\S+)", lower)
    if m and not quoted_q:
        url = m.group(1)
        if not url.startswith("http"):
            url = "https://" + url
        return {"url": url, "query": None, "mode": "url"}

    # @handle on youtube
    m = re.search(
        r"(?:open|go\s+to|visit)?\s*@(?P<h>[a-zA-Z0-9._]+)(?:\s+on\s+youtube)?",
        raw,
        re.I,
    )
    if m and re.search(r"\byoutube\b", lower):
        return {
            "url": youtube_handle_url(m.group("h")),
            "query": m.group("h"),
            "mode": "handle",
        }

    channels = bool(re.search(r"\bchannels?\b", lower))

    # open [the] <query> channel on youtube[.com]
    m = re.search(
        r"(?:open|go\s+to|visit|browse|play|show|find|search(?:\s+for)?)\s+"
        r"(?:the\s+)?"
        r"(?P<q>.+?)\s+"
        r"channels?\s+on\s+(?:www\.)?youtube(?:\.com)?\b",
        lower,
    )
    if m:
        q = quoted_q or m.group("q").strip(" .\"'")
        q = re.sub(r"\s+channels?$", "", q).strip()
        if q:
            return {
                "url": youtube_search_url(q, channels_only=True),
                "query": q,
                "mode": "channel_search",
            }

    # open [the] <query> on youtube[.com]  (video/channel/generic search)
    m = re.search(
        r"(?:open|go\s+to|visit|browse|play|show|find|search(?:\s+for)?)\s+"
        r"(?:the\s+)?"
        r"(?P<q>.+?)\s+"
        r"on\s+(?:www\.)?youtube(?:\.com)?\b",
        lower,
    )
    if m:
        q = quoted_q or m.group("q").strip(" .\"'")
        q = re.sub(r"\s+channels?$", "", q).strip()
        # strip trailing site words accidentally captured
        q = re.sub(r"\s+on\s+(?:www\.)?youtube(?:\.com)?$", "", q).strip()
        if q and q not in {"channel", "channels", "video", "videos"}:
            return {
                "url": youtube_search_url(q, channels_only=channels),
                "query": q,
                "mode": "channel_search" if channels else "search",
            }

    # open youtube channel <query>  /  youtube search <query>
    m = re.search(
        r"(?:open|go\s+to|visit|browse)?\s*"
        r"(?:www\.)?youtube(?:\.com)?\s+"
        r"(?:channels?\s+|search(?:\s+for)?\s+|videos?\s+)?"
        r"(?P<q>.+)$",
        lower,
    )
    if m:
        q = quoted_q or m.group("q").strip(" .\"'")
        q = re.sub(r"^(?:channels?|search|for|videos?)\s+", "", q).strip()
        if q and q not in {"com", ".com"}:
            return {
                "url": youtube_search_url(q, channels_only=channels or "channel" in lower),
                "query": q,
                "mode": "channel_search" if channels else "search",
            }

    return None


def _repair_linux_browser_env() -> None:
    """Silence Brave/Chromium spam from broken host.conf / fonts.conf on live USB."""
    import os
    import shutil
    import subprocess
    from pathlib import Path

    if os.name == "nt":
        return

    # Prefer system fixer (ISO); always fall back to inline repair for old sticks
    fixer = shutil.which("picosoul-fix-netconf")
    if fixer:
        try:
            subprocess.run([fixer], capture_output=True, timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _write_root(path: str, text: str) -> None:
        p = Path(path)
        try:
            if p.parent.is_dir() and (not p.exists() or os.access(path, os.W_OK)):
                p.write_text(text, encoding="utf-8")
                return
        except OSError:
            pass
        try:
            subprocess.run(
                ["sudo", "-n", "tee", path],
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

    host_conf = Path("/etc/host.conf")
    try:
        raw = host_conf.read_text(encoding="utf-8", errors="replace") if host_conf.is_file() else ""
    except OSError:
        raw = ""
    # Bare hostname / junk glibc rejects → rewrite to valid directives only
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    first = lines[0].lower() if lines else ""
    bad_host = (
        not lines
        or first in {"picosoul", "localhost"}
        or "order hosts" not in raw
        or any(
            not ln.startswith(("#", "order ", "multi ", "trim ", "nospoof ", "spoof", "reorder"))
            for ln in lines
        )
    )
    if bad_host:
        _write_root("/etc/host.conf", "order hosts,bind\nmulti on\n")

    fonts = Path("/etc/fonts/fonts.conf")
    try:
        fraw = fonts.read_text(encoding="utf-8", errors="replace") if fonts.is_file() else ""
    except OSError:
        fraw = ""
    # Stub without <dir> leaves fontconfig with no fonts → IceWM/Xft can crash
    if "<fontconfig" not in fraw or "<dir" not in fraw:
        _write_root(
            "/etc/fonts/fonts.conf",
            '<?xml version="1.0"?>\n'
            '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
            "<fontconfig>\n"
            "  <dir>/usr/share/fonts</dir>\n"
            "  <dir>/usr/local/share/fonts</dir>\n"
            '  <dir prefix="xdg">fonts</dir>\n'
            "  <dir>~/.fonts</dir>\n"
            "  <cachedir>/var/cache/fontconfig</cachedir>\n"
            '  <cachedir prefix="xdg">fontconfig</cachedir>\n'
            '  <include ignore_missing="yes">conf.d</include>\n'
            '  <include ignore_missing="yes">local.conf</include>\n'
            "</fontconfig>\n",
        )

    # Ensure TMPDIR is a real sticky /tmp (puffin mmap "Operation not permitted")
    os.environ.setdefault("TMPDIR", "/tmp")
    os.environ.setdefault("TMP", "/tmp")
    os.environ.setdefault("TEMP", "/tmp")
    try:
        subprocess.run(
            ["sudo", "-n", "chmod", "1777", "/tmp", "/var/tmp"],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _html_to_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|svg).*?>.*?</\1>", " ", html)
    text = re.sub(r"(?is)<!--.*?-->", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    for ent, ch in (
        ("&nbsp;", " "),
        ("&amp;", "&"),
        ("&lt;", "<"),
        ("&gt;", ">"),
        ("&quot;", '"'),
        ("&#39;", "'"),
    ):
        text = text.replace(ent, ch)
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def fetch_web(
    *,
    url: str | None = None,
    query: str | None = None,
    max_chars: int = 10000,
) -> ToolResult:
    """
    Fetch a page (or DuckDuckGo HTML results for a query) and return plain text
    for the LLM to answer from. Does not open a browser.
    """
    q = (query or "").strip()
    target = (url or "").strip()
    if not target and not q:
        return ToolResult(ok=False, message="web.fetch needs url= or query=")

    if not target:
        target = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
    else:
        target = normalize_url(target)
        if not target.startswith(("http://", "https://")):
            return ToolResult(
                ok=False,
                message=f"Not a fetchable URL: {url!r}",
                data={"url": url},
            )

    limit = max(500, min(int(max_chars or 10000), 50000))
    req = urllib.request.Request(
        target,
        headers={
            "User-Agent": _FETCH_UA,
            "Accept": "text/html,application/xhtml+xml,application/json,text/plain,*/*",
            "Accept-Language": "en-US,en;q=0.9",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read(min(600_000, limit * 40))
            ctype = (resp.headers.get("Content-Type") or "").lower()
            final_url = resp.geturl()
    except urllib.error.HTTPError as exc:
        return ToolResult(
            ok=False,
            message=f"Fetch HTTP {exc.code} for {target}",
            data={"url": target, "query": q or None},
        )
    except Exception as exc:  # noqa: BLE001
        return ToolResult(
            ok=False,
            message=f"Fetch failed: {exc}",
            data={"url": target, "query": q or None},
        )

    body = raw.decode("utf-8", errors="replace")
    if "json" in ctype or (body.lstrip().startswith(("{", "[")) and "html" not in ctype):
        text = body.strip()
    elif "html" in ctype or body.lstrip().lower().startswith("<!doctype") or "<html" in body[:500].lower():
        text = _html_to_text(body)
    else:
        text = body.strip()

    text = text[:limit]
    if not text:
        return ToolResult(
            ok=False,
            message=f"No extractable text from {final_url}",
            data={"url": final_url, "query": q or None},
        )
    header = f"Source: {final_url}"
    if q:
        header += f"\nQuery: {q}"
    return ToolResult(
        ok=True,
        message=f"{header}\n\n{text}",
        data={
            "url": final_url,
            "query": q or None,
            "chars": len(text),
            "content_type": ctype,
        },
    )


def _linux_browser_cmd(url: str, browser_key: str | None) -> list[str] | None:
    """Build a quiet browser launch argv for Linux (stderr must not hit agent TTY)."""
    import shutil

    if browser_key:
        mapped = {
            "chrome": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
            "edge": ("microsoft-edge", "microsoft-edge-stable"),
            "firefox": ("firefox",),
            "brave": ("brave-browser", "brave"),
            "picosurf": ("pico-surf", "picosurf"),
        }.get(browser_key, (browser_key,))
        for name in mapped:
            exe = shutil.which(name)
            if exe:
                return [exe, url]

    for name in (
        "xdg-open",
        "gio",
        "brave-browser",
        "brave",
        "pico-surf",
        "picosurf",
        "chromium",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
        "firefox",
    ):
        exe = shutil.which(name)
        if not exe:
            continue
        if name == "gio":
            return [exe, "open", url]
        return [exe, url]
    return None


def open_url(url: str, *, browser: str | None = None) -> ToolResult:
    """Open URL in default browser, or a named browser if given."""
    import os
    import subprocess

    final = normalize_url(url)
    if not final.startswith(("http://", "https://", "file:")):
        return ToolResult(
            ok=False,
            message=f"Not a valid URL: {url!r}",
            data={"url": url},
        )

    _repair_linux_browser_env()

    browser_key = (browser or "").strip().lower()
    if browser_key in _BROWSER_ALIASES:
        browser_key = _BROWSER_ALIASES[browser_key]
        try:
            import platform

            if platform.system() == "Windows":
                from osagent.tools.win_launch import launch_windows_app

                return launch_windows_app(browser_key, [final])
        except Exception as exc:  # noqa: BLE001
            return ToolResult(
                ok=False,
                message=f"Could not open in {browser_key}: {exc}",
                data={"url": final, "browser": browser_key},
            )
    else:
        browser_key = browser_key or None

    # Linux: spawn detached with stdout/stderr discarded so Chromium zygote
    # "Broken pipe" noise never lands on the agent console.
    if os.name != "nt":
        cmd = _linux_browser_cmd(final, browser_key)
        if cmd:
            try:
                subprocess.Popen(  # noqa: S603
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
                return ToolResult(
                    ok=True,
                    message=f"Opened {final}",
                    data={"url": final, "browser": browser_key},
                )
            except OSError as exc:
                return ToolResult(
                    ok=False,
                    message=f"Failed to open browser: {exc}",
                    data={"url": final},
                )

    try:
        ok = webbrowser.open(final, new=2)
    except Exception as exc:  # noqa: BLE001
        return ToolResult(ok=False, message=f"Failed to open browser: {exc}")
    if not ok:
        return ToolResult(
            ok=False,
            message=f"Browser open returned false for {final}",
            data={"url": final},
        )
    return ToolResult(
        ok=True,
        message=f"Opened {final}",
        data={"url": final},
    )


def resolve_open_target(raw_target: str) -> dict[str, Any] | None:
    """
    Classify an 'open …' target.
    Returns {"kind": "url"|"search"|"app"|"unknown", ...} or None if empty.
    """
    target = (raw_target or "").strip().strip('"')
    if not target:
        return None

    lower = target.lower()
    browser: str | None = None

    # Strip trailing "in browser" / "in chrome"
    m = re.match(
        r"^(?P<body>.+?)\s+in\s+(?:the\s+)?(?P<br>browser|chrome|edge|firefox|"
        r"brave|picosurf|pico surf|"
        r"google chrome|microsoft edge|msedge|mozilla firefox)\s*$",
        lower,
    )
    if m:
        target = m.group("body").strip()
        lower = target.lower()
        br = m.group("br")
        if br != "browser":
            browser = br

    # General "query on site" (youtube, github, amazon, …)
    try:
        from osagent.agent.planner import plan_utterance

        planned = plan_utterance("open " + target) or plan_utterance(target)
        if planned and planned.tool_id == "web.open" and planned.args.get("url"):
            return {
                "kind": "search",
                "url": planned.args["url"],
                "browser": browser,
                "plan": planned.label,
            }
    except Exception:
        pass

    # Site alias (google, youtube, …)
    if lower in SITE_ALIASES:
        return {"kind": "url", "url": SITE_ALIASES[lower], "browser": browser}

    # Explicit URL / domain — but not "foo on youtube.com" prose
    if looks_like_url(target) and " " not in target.strip():
        return {"kind": "url", "url": normalize_url(target), "browser": browser}

    # "google search" alone already covered; "google search for cats"
    m = re.match(r"^google\s+search(?:\s+for)?\s+(.+)$", lower)
    if m:
        return {"kind": "search", "url": google_search_url(m.group(1)), "browser": browser}

    if lower in {"google search", "search google"}:
        return {"kind": "url", "url": SITE_ALIASES["google"], "browser": browser}

    return {"kind": "unknown", "target": target, "browser": browser}
