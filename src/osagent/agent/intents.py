"""Deterministic intent → tool mapping for reliable local-model execution."""

from __future__ import annotations

import re
from typing import Any

from osagent.agent.intent_types import IntentMatch
from osagent.platform_info import HostOS, detect_os

# Re-export for callers
__all__ = ["IntentMatch", "match_intent", "looks_like_action_without_tool"]

# Shared "ask / report" verbs — tell/show/share/what/get all mean the same for status tools
_ASK = (
    r"(?:tell(?:\s+me)?|show(?:\s+me)?|share(?:\s+with\s+me)?|give(?:\s+me)?|"
    r"what(?:'s|\s+is|\s+are)?|whats|how\s+much|how\s+many|check|get|display|"
    r"report|read|print|list)"
)


def match_intent(text: str, host: HostOS | None = None) -> IntentMatch | None:
    """Return a tool call if the user utterance is a clear desktop action."""
    raw = (text or "").strip()
    if not raw:
        return None
    lower = raw.lower()
    host = host or detect_os()
    linux = host == HostOS.LINUX

    # General structured planner first (web-on-site, recent docs, …)
    from osagent.agent.planner import plan_utterance

    planned = plan_utterance(raw)
    if planned:
        return planned

    # Live web facts (gold/FX/weather…) before sysadmin / learned — local models
    # otherwise invent system.info or echo a bare TOOL line.
    web_fact = _match_live_web_fact(raw, lower)
    if web_fact:
        return web_fact

    if linux:
        research = _match_web_research(raw, lower)
        if research:
            from osagent.tools.picosurf_research import research_binary

            if research_binary():
                return research

    # --- Linux sysadmin shortcuts (WSL / Debian / antiX) ---
    if linux:
        linux_hit = _match_linux_sysadmin(lower, raw=raw)
        if linux_hit:
            return linux_hit

    # Built-in Windows / shared intents continue below; learned phrases are
    # checked at the end so curated routes always win.

    os_prefix = "linux" if linux else "windows"

    # Brightness get — "tell me / show / what is brightness"
    if re.search(r"\bbrightness\b", lower) and re.search(rf"\b{_ASK}\b", lower) and not re.search(
        r"\b(set|change|to\s+\d|increase|decrease|reduce|raise|lower|make)\b",
        lower,
    ):
        return IntentMatch(
            f"{os_prefix}.display.get_brightness",
            {},
            "get brightness",
        )

    # Brightness: "set/reduce/increase brightness to 10%" / "brightness 10"
    m = re.search(
        r"\b(?:set|change|reduce|lower|increase|raise|make)?\s*"
        r"brightness\s*(?:to\s*)?(\d{1,3})\s*%?",
        lower,
    )
    if not m:
        m = re.search(r"\bbrightness\s*(?:at|=)?\s*(\d{1,3})\s*%", lower)
    if m and any(w in lower for w in ("brightness", "bright")):
        pct = max(0, min(100, int(m.group(1))))
        return IntentMatch(
            f"{os_prefix}.display.set_brightness",
            {"percent": pct},
            f"set brightness to {pct}%",
        )

    # Battery status — "tell me / show / share / what is battery…"
    if re.search(r"\bbatter(?:y|ies)\b", lower) and (
        re.search(rf"\b{_ASK}\b", lower)
        or re.search(r"\b(status|percent|percentage|level|charge|remaining)\b", lower)
        or lower.strip() in {"battery", "battery status", "battery percent"}
    ):
        return IntentMatch(f"{os_prefix}.battery.status", {}, "battery status")

    # Uptime / last boot
    if re.search(r"\b(uptime|last\s+boot|boot\s+time)\b", lower):
        if linux:
            return IntentMatch("linux.system.uptime", {}, "system uptime")
        return IntentMatch("windows.system.uptime", {}, "system uptime")

    # Disk free / storage
    if re.search(
        r"\b(disk|drive|storage)\b.*\b(free|space|usage|status)\b|"
        r"\b(free|space)\b.*\b(disk|drive|storage)\b|"
        rf"\b{_ASK}\b.*\b(disk|drive|storage)\b",
        lower,
    ):
        if linux:
            return IntentMatch("linux.disk.free", {}, "disk free space")
        return IntentMatch("files.disk_free", {}, "disk free space")

    # Volume get (current level) — before set/adjust
    if re.search(r"\bvolume\b", lower) and (
        re.search(rf"\b{_ASK}\b", lower)
        or re.search(r"\b(status|level|percent|now|current)\b", lower)
        or lower.strip() in {"volume", "volume status", "volume level", "volume percent"}
    ) and not re.search(
        r"\b(set|change|to\s+\d|up|down|mute|reset|restore|increase|decrease|"
        r"louder|quieter)\b",
        lower,
    ):
        return IntentMatch(f"{os_prefix}.volume.get", {}, "get volume")

    # Volume reset / restore → unmute + default level (avoid LLM hang)
    if re.search(
        r"\b(reset|restore|default)\b.*\bvolume\b|\bvolume\b.*\b(reset|restore|default)\b",
        lower,
    ):
        pct = 50
        m = re.search(r"(\d{1,3})\s*%?", lower)
        if m:
            pct = max(0, min(100, int(m.group(1))))
        return IntentMatch(
            f"{os_prefix}.volume.reset",
            {"percent": pct},
            f"reset volume to {pct}%",
        )

    # Volume absolute
    m = re.search(
        r"\b(?:set|change)?\s*volume\s*(?:to\s*)?(\d{1,3})\s*%?",
        lower,
    )
    if m and "volume" in lower and not any(
        w in lower
        for w in (
            "up",
            "down",
            "increase",
            "decrease",
            "louder",
            "quieter",
            "mute",
            "reset",
            "restore",
            "default",
        )
    ):
        pct = max(0, min(100, int(m.group(1))))
        return IntentMatch(
            f"{os_prefix}.volume.set_percent",
            {"percent": pct},
            f"set volume to {pct}%",
        )

    # Volume relative
    if re.search(r"\b(volume\s+up|increase\s+volume|louder|turn\s+up\s+(the\s+)?volume)\b", lower):
        delta = 10
        m = re.search(r"(\d{1,3})\s*%?", lower)
        if m:
            delta = max(1, min(50, int(m.group(1))))
        return IntentMatch(
            f"{os_prefix}.volume.adjust", {"delta": delta}, f"volume +{delta}"
        )
    if re.search(
        r"\b(volume\s+down|decrease\s+volume|quieter|lower\s+volume|turn\s+down\s+(the\s+)?volume|"
        r"reduce\s+volume)\b",
        lower,
    ):
        delta = 10
        m = re.search(r"(\d{1,3})\s*%?", lower)
        if m:
            delta = max(1, min(50, int(m.group(1))))
        return IntentMatch(
            f"{os_prefix}.volume.adjust", {"delta": -delta}, f"volume -{delta}"
        )

    if re.search(r"\bunmute\b", lower):
        return IntentMatch(f"{os_prefix}.volume.mute", {"muted": False}, "unmute")
    if re.search(r"\bmute\b", lower) and "unmute" not in lower:
        return IntentMatch(f"{os_prefix}.volume.mute", {"muted": True}, "mute")

    # --- New/blank document in Office / Notepad / LibreOffice ---
    doc = _match_new_document(lower)
    if doc:
        return doc

    # --- Find executable (possibly and open) ---
    find_open = _match_find_and_open(lower)
    if find_open:
        return find_open

    # --- Residual web / URL (planner already handled on-site searches) ---
    web = _match_web_intent(lower, raw)
    if web:
        return web

    # Close apps — same names as open/launch; confirmation happens in the tool
    app_close = _match_app_close(lower)
    if app_close:
        return app_close

    # Launch apps — known aliases OR fuzzy name (never websites / on-site phrases)
    from osagent.agent.planner import looks_like_web_request

    if looks_like_web_request(raw):
        pass  # do not app.launch
    else:
        app = _match_app_launch(lower)
        if app:
            return app

    # Latest files — fast scoped search (not entire user profile)
    # Covers: "find last 10 files updated by me", "find recent updated files"
    if (
        re.search(
            r"\b(latest|recent|newest|last)\b.*\b"
            r"(file|files|document|documents|updated|edited|modified|changed|saved)\b",
            lower,
        )
        or re.search(
            r"\b(file|files|document|documents)\b.*\b"
            r"(latest|recent|newest|updated|edited|modified)\b",
            lower,
        )
        or re.search(
            r"\b(updated|edited|modified)\s+by\s+me\b",
            lower,
        )
    ):
        # Typed recency ("last updated ppts") is handled by the planner already
        from osagent.agent.planner import _wants_containing_folder
        from osagent.tools.recent_open import FILE_KIND_WORDS

        if any(
            re.search(rf"\b{re.escape(k)}\b", lower)
            for k in FILE_KIND_WORDS
            if k not in {"file", "files", "document", "documents"}
        ):
            pass  # fall through — should have been planned; avoid wrong generic search
        elif _wants_containing_folder(lower):
            # "open folder of last updated file" → Explorer, not a list dump
            return IntentMatch(
                "files.open_recent",
                {"kind": "file", "open": True, "open_folder": True, "count": 1},
                "open folder of latest file",
            )
        else:
            count = (
                1
                if re.search(r"\bfile\b", lower) and not re.search(r"\bfiles\b", lower)
                else 5
            )
            m = re.search(r"\b(\d{1,2})\b", lower)
            if m:
                count = max(1, min(30, int(m.group(1))))
            return IntentMatch(
                "files.find_recent",
                {"count": count, "scope": "quick", "depth": 6},
                f"find {count} recent file(s)",
            )

    # Printers — default first (more specific than "list printers")
    if re.search(
        r"\bdefault\s+printers?\b|\bprinters?\b.*\bdefault\b|\bcurrent\s+(default\s+)?printer\b",
        lower,
    ) or re.search(
        r"\b(name|which|what)\b.*\b(default\s+)?printer\b|\bprinter\s+name\b",
        lower,
    ):
        # "set/change default printer to X" is different
        if not re.search(r"\b(set|change|make|switch)\b.*\bdefault\b", lower):
            return IntentMatch(
                f"{os_prefix}.printers.default",
                {},
                "show default printer",
            )
    if re.search(
        r"\b(list|show|what)\b.*\bprinters\b",
        lower,
    ) or re.search(
        r"\bprinters\b.*\b(list|installed|available|all)\b",
        lower,
    ):
        return IntentMatch(f"{os_prefix}.printers.list", {}, "list printers")
    # Singular "show printer" without default → still list (overview)
    if re.search(r"\b(list|show)\b.*\bprinter\b", lower) and "default" not in lower:
        return IntentMatch(f"{os_prefix}.printers.list", {}, "list printers")

    # Bluetooth devices / connections
    if re.search(r"\bbluetooth\b", lower) and (
        re.search(rf"\b{_ASK}\b", lower)
        or re.search(
            r"\b(active|connected|connection|connections|paired|pairing|"
            r"devices?|headset|headphone|earbuds?)\b",
            lower,
        )
    ):
        return IntentMatch(
            f"{os_prefix}.bluetooth.list", {}, "list bluetooth devices"
        )

    # Contrast (must be before resolution — "screen" alone must not steal this)
    if re.search(r"\bcontrast\b", lower) and not re.search(
        r"\b(resolution|pixels?)\b", lower
    ):
        return IntentMatch(
            f"{os_prefix}.display.get_contrast",
            {},
            "get contrast settings",
        )

    # Screen resolution only (explicit resolution/pixels — not contrast/brightness)
    if re.search(
        r"\b(screen|display|monitor)\b.*\b(resolution|pixels?)\b",
        lower,
    ) or re.search(
        r"\b(resolution|what\s+resolution)\b",
        lower,
    ):
        return IntentMatch(f"{os_prefix}.display.info", {}, "get display resolution")

    # Brightness get (without a percent target — set is handled above)
    if re.search(r"\b(brightness|how\s+bright)\b", lower) and not re.search(
        r"\b\d{1,3}\b", lower
    ):
        return IntentMatch(
            f"{os_prefix}.display.get_brightness",
            {},
            "get brightness",
        )

    # Which LLM / model (never fall through to chat or inventory)
    if re.search(
        r"\b(?:which|what|who)\b.+\b(?:llm|model|ai|engine|provider)\b|"
        r"\b(?:llm|model)\b.+\b(?:are\s+you\s+using|do\s+you\s+use|in\s+use|active|configured)\b|"
        r"\b(?:are\s+you\s+using|using)\b.+\b(?:gemini|claude|gpt|openai|groq|local|qwen|llama)\b|"
        r"\bllm\s+status\b|\bmodel\s+status\b|\bwhich\s+model\b",
        lower,
    ):
        return IntentMatch("system.llm.status", {}, "LLM status")

    # Hardware / System Information (Windows + shared phrasing)
    if re.search(
        r"\b("
        r"system\s+information|system\s+info|hardware\s+(?:info|details|report|specs?)|"
        r"device\s+specs?|pc\s+specs?|my\s+specs?|machine\s+specs?|"
        r"about\s+this\s+(?:pc|computer|machine|laptop|device)|"
        r"what(?:'s|\s+is)\s+(?:my\s+)?(?:cpu|ram|gpu|hardware)|"
        r"show\s+(?:my\s+)?hardware|hardware\s+summary"
        r")\b",
        lower,
    ):
        return IntentMatch(
            f"{os_prefix}.system.hardware_report",
            {},
            "system information (hardware)",
        )

    # System inventory
    if re.search(
        r"\b(refresh|rebuild|rescan|update)\b.*\b(inventory|app\s+map|app\s+index)\b",
        lower,
    ) or re.search(r"\b(inventory|app\s+index)\b.*\b(refresh|rebuild|rescan)\b", lower):
        return IntentMatch(
            "system.inventory.refresh",
            {"wait": False},
            "refresh inventory",
        )
    if re.search(
        r"\b(hardware|display|audio|printer|bluetooth|network|power)\b.*\b"
        r"(settings|capabilities|commands|options)\b",
        lower,
    ) or re.search(
        r"\b(what|which)\b.*\b(settings|commands|options)\b.*\b"
        r"(available|supported|can\s+(?:you|i)|work)\b",
        lower,
    ) or re.search(
        r"\b(app|application)\b.*\b(capabilities|commands|options)\b",
        lower,
    ) or re.search(r"\binventory\b.*\b(capabilities|settings)\b", lower):
        return IntentMatch(
            "system.inventory.capabilities",
            {},
            "inventory capabilities",
        )
    if re.search(
        r"\b(inventory|app\s+map|known\s+apps|indexed\s+apps)\b",
        lower,
    ) or re.search(r"\bwhat\b.*\b(apps|programs)\b.*\b(know|indexed|mapped)\b", lower):
        return IntentMatch("system.inventory.status", {}, "inventory status")

    # Settings HTML UI / wallpaper
    settings = _match_settings(lower)
    if settings:
        return settings

    # Default apps for file types (LibreOffice / ArtCraft / VLC / PhotoCraft)
    defaults = _match_default_apps(lower)
    if defaults:
        return defaults

    # Auto-learned phrases (after built-ins so curated routes always win)
    try:
        from osagent.agent.learned_intents import match_learned

        learned = match_learned(raw)
        if learned:
            return learned
    except Exception:
        pass

    return None


def _match_live_web_fact(raw: str, lower: str) -> IntentMatch | None:
    """Route price/news/weather questions to web.fetch (skip LLM tool guessing)."""
    if re.search(
        r"\b(gold|silver|platinum)\b.+\b(rate|price|spot)\b|"
        r"\b(rate|price|spot)\b.+\b(gold|silver|platinum)\b|"
        r"\b(?:24k|22k|18k)\b.+\b(gold|rate|price)\b",
        lower,
    ):
        return IntentMatch(
            "web.fetch",
            {"query": raw.strip()},
            "live metal price",
        )
    if re.search(
        r"\b(bitcoin|btc|ethereum|eth|crypto)\b.+\b(price|rate|value)\b|"
        r"\b(price|rate|value)\b.+\b(bitcoin|btc|ethereum|eth)\b|"
        r"\b(exchange\s+rate|fx\s+rate|usd\s*/\s*aed|aed\s*/\s*usd)\b|"
        r"\b(stock|share)\s+price\b",
        lower,
    ):
        return IntentMatch(
            "web.fetch",
            {"query": raw.strip()},
            "live market price",
        )
    if re.search(
        r"\b(weather|temperature|forecast)\b|"
        r"\bhow\s+(?:hot|cold|warm)\b.+\b(today|outside|now)\b",
        lower,
    ) and re.search(rf"\b{_ASK}\b|\b(today|now|outside|forecast)\b", lower):
        return IntentMatch(
            "web.fetch",
            {"query": raw.strip()},
            "live weather",
        )
    # "what is the current/today's/latest … rate|price"
    if re.search(
        rf"\b{_ASK}\b.+\b(?:current|today'?s|latest)\b.+\b(rate|price)\b|"
        rf"\b(?:current|today'?s|latest)\b.+\b(rate|price)\b",
        lower,
    ) and not re.search(
        r"\b(brightness|volume|battery|disk|memory|cpu|uptime|bandwidth)\b",
        lower,
    ):
        return IntentMatch(
            "web.fetch",
            {"query": raw.strip()},
            "live rate/price",
        )
    return None


_LOCAL_TOPIC = re.compile(
    r"\b(files?|folders?|director(?:y|ies)|documents?|pdfs?|logs?|this\s+(?:pc|computer|machine|system)|"
    r"my\s+(?:pc|computer|system|disk|cpu|ram|memory|battery)|installed|processes|packages?|"
    r"picosoul|pico\s*-?\s*surf|deep\s+agent)\b|https?://|~/|/[a-z0-9_.-]+/",
    re.I,
)

_RESEARCH_PATTERNS = (
    # "research solar panels", "do some research on …", "can you research …"
    r"^(?:(?:please|pls|can\s+you|could\s+you|help\s+me)\s+)*"
    r"(?:(?:do|run|make)\s+(?:a\s+|some\s+|an?\s+)?)?research\s+(?:on\s+|about\s+|into\s+|for\s+)?\S+",
    # news
    r"\b(?:summari[sz]e|summary|tell|give|show|get|what(?:'s|\s+is|\s+are)?|whats|latest|today'?s?|"
    r"top|breaking|current|any|catch\s+me\s+up)\b.*\b(?:news|headlines)\b",
    r"\b(?:news|headlines)\b.*\b(?:today|now|summary|update|latest)\b",
    # comparisons and prices
    r"\bcompare\b.*\b(?:prices?|costs?|rates?|deals?|plans?|reviews?)\b",
    r"\b(?:price|cost)\s+comparison\b",
    r"^(?:(?:please|pls|can\s+you|could\s+you|help\s+me)\s+)*compare\s+\S+.*\s(?:and|vs\.?|versus|with|to|or)\s+\S+",
    r"\b(?:cheapest|best\s+price|lowest\s+price|best\s+deals?)\b",
    r"\b(?:what(?:'s|\s+is|\s+are)?|whats|how\s+much|check|find)\b.*\bprices?\s+(?:of|for)\b",
    r"\bhow\s+much\s+(?:does|do|is|are)\b.*\bcost\b",
    # recommendations and reviews
    r"\b(?:find|what(?:'s|\s+is|\s+are)?|whats|which\s+is|recommend)\s+(?:me\s+)?(?:the\s+)?(?:best|top\s+\d+)\b",
    r"\b(?:reviews?|ratings?)\s+(?:of|for|on)\b",
)


def _match_web_research(raw: str, lower: str) -> IntentMatch | None:
    """News, comparisons and research requests that belong on the open web."""
    text = lower.strip()
    if len(text.split()) < 2 or _LOCAL_TOPIC.search(text):
        return None
    if re.match(r"^(?:open|go\s+to|goto|visit|browse|navigate|install|uninstall|remove|close|kill|launch)\b", text):
        return None
    if any(re.search(pattern, text) for pattern in _RESEARCH_PATTERNS):
        return IntentMatch("web.fetch", {"query": raw.strip()}, "web research")
    return None


def _match_settings(lower: str) -> IntentMatch | None:
    """open settings UI / set wallpaper."""
    if re.search(
        r"\b(open|show|launch|start)\b.+\b(settings|settings\s+page|settings\s+ui|"
        r"control\s+panel|preferences\s+page)\b",
        lower,
    ) or re.search(
        r"\b(picosoul\s+settings|settings\s+page|html\s+settings)\b",
        lower,
    ) or lower.strip() in {"settings", "open settings", "show settings"}:
        return IntentMatch("settings.open", {}, "open settings UI")

    if re.search(r"\b(solid\s+blue|brand\s+blue)\b.+\b(wallpaper|background|desktop)\b", lower) or re.search(
        r"\b(wallpaper|background|desktop)\b.+\b(solid\s+blue|brand\s+blue)\b",
        lower,
    ):
        return IntentMatch(
            "settings.set_wallpaper",
            {"solid_only": True},
            "solid blue desktop",
        )

    m = re.search(
        r"\b(?:set|change|use)\b.+\b(?:wallpaper|background)\b.+\b(?:to|as)\s+(?P<path>\S+)\s*$",
        lower,
    )
    if m:
        return IntentMatch(
            "settings.set_wallpaper",
            {"path": m.group("path")},
            f"set wallpaper {m.group('path')}",
        )

    if re.search(
        r"\b(reset|restore|default)\b.+\b(wallpaper|background)\b|"
        r"\b(wallpaper|background)\b.+\b(brand|picosoul|default)\b",
        lower,
    ):
        return IntentMatch("settings.set_wallpaper", {"path": ""}, "brand wallpaper")

    return None


def _match_default_apps(lower: str) -> IntentMatch | None:
    """show/edit/set default apps for file types."""
    # set default for photos to photocraft / set spreadsheet default to libreoffice
    m = re.search(
        r"\b(?:set|change|switch|use)\b.+\bdefault\b.+\b"
        r"(?P<cat>documents?|spreadsheets?|presentations?|pdfs?|photos?|images?|"
        r"audio|sound|music|videos?|movies?|word|excel|powerpoint|ppt|xls|doc)\b.+\b"
        r"(?:to|as)\s+(?P<app>[\w .-]+)\s*$",
        lower,
    )
    if not m:
        m = re.search(
            r"\b(?:set|change)\b\s+(?P<cat>documents?|spreadsheets?|presentations?|"
            r"pdfs?|photos?|images?|audio|sound|videos?)\s+"
            r"(?:default\s+)?(?:app\s+)?(?:to\s+)?(?P<app>[\w .-]+)\s*$",
            lower,
        )
    if m:
        return IntentMatch(
            "apps.defaults",
            {
                "action": "set",
                "category": m.group("cat").strip(),
                "app": m.group("app").strip(),
            },
            f"set default {m.group('cat')} -> {m.group('app')}",
        )

    if re.search(
        r"\b(edit|change|configure|setup|set\s+up|choose|pick)\b.+\b"
        r"(default\s+apps?|file\s+associations?|default\s+programs?|"
        r"open\s+with|mime)\b",
        lower,
    ) or re.search(
        r"\b(default\s+apps?|file\s+associations?)\b.+\b(edit|change|setup|configure)\b",
        lower,
    ):
        return IntentMatch("apps.defaults", {"action": "edit"}, "edit default apps")

    if re.search(
        r"\b(show|see|list|what|which|view|display)\b.+\b"
        r"(default\s+apps?|file\s+associations?|default\s+programs?|"
        r"opens?\s+\w+\s+files?)\b",
        lower,
    ) or re.search(
        r"\b(default\s+apps?|file\s+associations?)\b",
        lower,
    ):
        return IntentMatch("apps.defaults", {"action": "show"}, "show default apps")

    if re.search(r"\bapply\b.+\b(mime|default\s+apps?|xdg)\b", lower):
        return IntentMatch("apps.defaults", {"action": "apply"}, "apply MIME defaults")

    return None


def _match_new_document(lower: str) -> IntentMatch | None:
    """open/create a new/blank excel|word|txt|… file → launch the app."""
    from osagent.tools.win_launch import FILE_TYPE_APPS

    # Do not steal "open last/latest … file" (handled by open_recent)
    if re.search(r"\b(last|latest|newest|recent)\b", lower):
        return None

    # open [a] [new|blank] <type> [file|document|spreadsheet|workbook|presentation]
    m = re.match(
        r"^(?:open|create|start|make|launch)\s+"
        r"(?:a\s+|an\s+)?"
        r"(?:new\s+|blank\s+|empty\s+)?"
        r"(?P<kind>excel|xls|xlsx|spreadsheet|workbook|word|doc|docx|"
        r"powerpoint|ppt|pptx|presentation|notepad|text\s+file|text|txt)"
        r"(?:\s+file|\s+document|\s+spreadsheet|\s+workbook|\s+presentation)?\s*$",
        lower,
    )
    if not m:
        # "new excel file" / "blank spreadsheet" without open/
        m = re.match(
            r"^(?:a\s+|an\s+)?"
            r"(?:new\s+|blank\s+|empty\s+)"
            r"(?P<kind>excel|xls|xlsx|spreadsheet|workbook|word|doc|docx|"
            r"powerpoint|ppt|pptx|presentation|text\s+file|text|txt)"
            r"(?:\s+file|\s+document)?\s*$",
            lower,
        )
    if not m:
        return None
    kind = re.sub(r"\s+", " ", m.group("kind").strip())
    app = FILE_TYPE_APPS.get(kind)
    if not app:
        return None
    return IntentMatch(
        "app.launch", {"target": app, "new_document": True}, f"open new {app}"
    )


def _match_web_intent(lower: str, raw: str) -> IntentMatch | None:
    from osagent.tools.web_open import (
        SITE_ALIASES,
        looks_like_url,
        normalize_url,
        resolve_open_target,
    )

    # Explicit search phrases
    m = re.match(
        r"^(?:google|bing)?\s*search\s+(?:the\s+web\s+)?(?:for\s+)?(.+)$",
        lower,
    )
    if m and m.group(1).strip() not in {"google", "bing", "the web", "web"}:
        query = m.group(1).strip()
        # "search google" alone → homepage handled below; "search for X"
        if query not in SITE_ALIASES and query != "google":
            engine = "bing" if lower.startswith("bing") else "google"
            return IntentMatch(
                "web.search",
                {"query": query, "engine": engine},
                f"search {engine} for {query}",
            )

    m = re.match(r"^(?:look\s+up|search\s+for|google)\s+(.+)$", lower)
    if m:
        query = m.group(1).strip()
        # "google chrome" is an app, not a search
        if query in {"chrome", "google chrome"} or query.startswith("chrome "):
            pass
        elif query in SITE_ALIASES or looks_like_url(query):
            pass
        else:
            return IntentMatch(
                "web.search",
                {"query": query, "engine": "google"},
                f"search google for {query}",
            )

    # "open / go to / visit / browse …"
    m = re.match(
        r"^(?:open|go\s+to|goto|visit|browse|navigate\s+to)\s+"
        r"(?:the\s+)?(.+?)\s*$",
        lower,
    )
    if m:
        target = m.group(1).strip(" .")
        # Preserve original casing for URLs from raw when possible
        raw_m = re.match(
            r"^(?:open|go\s+to|goto|visit|browse|navigate\s+to)\s+"
            r"(?:the\s+)?(.+?)\s*$",
            raw,
            re.I,
        )
        raw_target = raw_m.group(1).strip(" .") if raw_m else target

        classified = resolve_open_target(raw_target)
        if classified and classified["kind"] in {"url", "search"}:
            args: dict[str, Any] = {"url": classified["url"]}
            if classified.get("browser"):
                args["browser"] = classified["browser"]
            return IntentMatch("web.open", args, f"open {classified['url']}")

        # "open google search" / site aliases already in resolve; double-check sites
        body = re.sub(
            r"\s+in\s+(?:the\s+)?(?:browser|chrome|edge|firefox|google chrome|"
            r"microsoft edge|msedge|mozilla firefox)\s*$",
            "",
            target,
            flags=re.I,
        ).strip()
        if body in SITE_ALIASES or looks_like_url(body):
            args = {"url": normalize_url(body)}
            br = classified.get("browser") if classified else None
            if br:
                args["browser"] = br
            return IntentMatch("web.open", args, f"open {args['url']}")

        # Fall through — may be app launch

    # Bare "google search" / "google.com"
    if lower in SITE_ALIASES or looks_like_url(lower):
        return IntentMatch(
            "web.open",
            {"url": normalize_url(lower)},
            f"open {normalize_url(lower)}",
        )

    return None


def _match_app_close(lower: str) -> IntentMatch | None:
    m = re.match(
        r"^(?:close|quit|exit|kill)\s+(?:the\s+)?(.+?)(?:\s+app|\s+application)?\s*$",
        lower,
    )
    if not m:
        return None
    target = m.group(1).strip(" .")
    if not target or target in {
        "file",
        "folder",
        "this",
        "it",
        "window",
        "audio",
        "voice",
        "listening",
        "microphone",
        "mic",
    }:
        return None
    if target in {"settings", "picosoul settings"}:
        target = "settings"
    return IntentMatch(
        "app.close",
        {"target": target, "name": target},
        f"close {target}",
    )


def _match_app_launch(lower: str) -> IntentMatch | None:
    from osagent.tools.web_open import SITE_ALIASES, looks_like_url, resolve_open_target
    from osagent.tools.win_launch import ALIASES

    m = re.match(
        r"^(?:launch|open|start|run)\s+(?:the\s+)?(.+?)(?:\s+app|\s+application)?\s*$",
        lower,
    )
    if not m:
        return None

    target = m.group(1).strip(" .")
    if not target or target in {"file", "folder", "this"}:
        return None
    if target in {"settings", "picosoul settings"}:
        return IntentMatch("settings.open", {}, "open settings UI")
    if target in {"browser", "web browser"}:
        return IntentMatch("app.launch", {"target": "browser"}, "launch browser")

    # Never treat websites / YouTube / web searches as apps
    if re.search(r"\byoutube\.?com?\b|\bon\s+youtube\b|\bhttps?://", target):
        return None
    classified = resolve_open_target(target)
    if classified and classified["kind"] in {"url", "search"}:
        return None
    if looks_like_url(target) or target in SITE_ALIASES:
        return None

    # Strip "in browser" leftovers that aren't real apps
    if re.search(r"\bin\s+(?:the\s+)?browser\b", target):
        return None

    known = {k.lower() for k in ALIASES}

    # "new excel file" / "blank word document" left over → map to app
    # Never map "last/latest ppt" or "aayushi image" here
    from osagent.tools.recent_open import FILE_KIND_WORDS

    if re.search(r"\b(last|latest|newest|recent|updated|modified)\b", target):
        return None
    if any(re.search(rf"\b{re.escape(k)}\b", target) for k in FILE_KIND_WORDS):
        return None

    from osagent.tools.win_launch import FILE_TYPE_APPS

    for kind, app in sorted(FILE_TYPE_APPS.items(), key=lambda kv: -len(kv[0])):
        if kind in target and app in known:
            return IntentMatch("app.launch", {"target": app}, f"launch {app}")

    # Exact known app, or path-like / .exe
    if (
        target in known
        or target.endswith(".exe")
        or "\\" in target
        or "/" in target
        or target.startswith("%")
    ):
        return IntentMatch("app.launch", {"target": target}, f"launch {target}")

    # Single/multi-word app-like token → launch with fuzzy filesystem search
    # (e.g. "open gnucache", "open GnuCashPortable")
    if re.fullmatch(r"[a-z0-9][a-z0-9 _.\-]{1,60}", target) and not looks_like_url(
        target
    ):
        return IntentMatch("app.launch", {"target": target}, f"launch {target}")

    return None


def _match_find_and_open(lower: str) -> IntentMatch | None:
    """look for / find <name> executable [on desktop] and open/launch it"""
    # File-by-name+type is handled by planner (files.open_named) — never treat as exe
    from osagent.tools.recent_open import FILE_KIND_WORDS

    if any(re.search(rf"\b{re.escape(k)}\b", lower) for k in FILE_KIND_WORDS):
        return None

    m = re.match(
        r"^(?:look\s+for|find|search\s+for|locate)\s+"
        r"(?:the\s+)?"
        r"(?P<name>.+?)"
        r"(?:\s+executable|\s+exe|\s+app|\s+application|\s+program)?"
        r"(?:\s+on\s+(?:the\s+)?desktop)?"
        r"(?:\s+and\s+(?:open|launch|run|start)(?:\s+it)?)?"
        r"\s*$",
        lower,
    )
    if not m:
        return None
    name = m.group("name").strip(" .")
    # strip trailing "on desktop" left inside name
    name = re.sub(r"\s+on\s+(?:the\s+)?desktop$", "", name).strip()
    name = re.sub(
        r"\s+(?:executable|exe|app|application|program)$",
        "",
        name,
    ).strip()
    if not name or len(name) < 2:
        return None
    # Prefer launch (fuzzy find + open) over find-only when user said open
    if re.search(r"\b(open|launch|run|start)\b", lower):
        return IntentMatch("app.launch", {"target": name}, f"find and launch {name}")
    return IntentMatch("app.find", {"query": name}, f"find app {name}")


_ACTION_TALK = re.compile(
    r"\b(i('ll| will)|let me|going to|i am going to|setting|changing|reducing|"
    r"increasing|launching|opening|closing|running|i can set|i'll set)\b",
    re.I,
)


def looks_like_action_without_tool(text: str) -> bool:
    """True if the model claimed it would act but issued no TOOL line."""
    if not text:
        return False
    if re.search(r"^\s*TOOL\s+\S+", text, re.M):
        return False
    return bool(_ACTION_TALK.search(text))


def _match_linux_sysadmin(lower: str, *, raw: str = "") -> IntentMatch | None:
    """Deterministic Linux admin phrases (packages, services, memory, network)."""
    # Wi‑Fi connect first (preserve SSID case from raw text)
    m = re.search(
        r"\b(?:connect(?:\s+to)?|join)\s+(?:the\s+)?(?:wifi|wi[\s-]?fi|wireless)"
        r"(?:\s+network)?\s+(?:called\s+|named\s+)?[\"']?(?P<ssid>[^\"']+?)[\"']?"
        r"(?:\s+(?:with\s+)?(?:password|pass|pwd)\s+[\"']?(?P<pw>[^\"']+)[\"']?)?\s*$",
        lower,
    )
    if m:
        # Map span back onto original text for case-correct SSID
        ssid = m.group("ssid").strip(" .")
        pw = (m.group("pw") or "").strip()
        if raw:
            rm = re.search(
                r"\b(?:connect(?:\s+to)?|join)\s+(?:the\s+)?(?:wifi|wi[\s-]?fi|wireless)"
                r"(?:\s+network)?\s+(?:called\s+|named\s+)?[\"']?(?P<ssid>[^\"']+?)[\"']?"
                r"(?:\s+(?:with\s+)?(?:password|pass|pwd)\s+[\"']?(?P<pw>[^\"']+)[\"']?)?\s*$",
                raw,
                flags=re.I,
            )
            if rm:
                ssid = rm.group("ssid").strip(" .")
                if rm.group("pw"):
                    pw = rm.group("pw").strip()
        args: dict = {"ssid": ssid}
        if pw:
            args["password"] = pw
        return IntentMatch("linux.network.wifi_connect", args, f"wifi connect {ssid}")

    if re.search(
        r"\b(list\s+wifi|wifi\s+networks|scan\s+wifi|available\s+wifi|wireless\s+networks)\b",
        lower,
    ):
        return IntentMatch("linux.network.wifi_list", {}, "list wifi")

    # Catalog phrase map (firewall, mounts, docker, health, …)
    try:
        from osagent.tools.catalog.loader import linux_catalog_phrase_intents

        for pattern, tool_id, args in linux_catalog_phrase_intents():
            if pattern.search(lower):
                return IntentMatch(tool_id, dict(args), f"catalog {tool_id}")
    except Exception:
        pass

    # Memory / RAM
    if re.search(
        r"\b(memory|ram|swap)\b.*\b(status|usage|free|used|how\s+much)\b|"
        rf"\b{_ASK}\b.*\b(memory|ram|swap)\b|"
        r"\b(free\s+memory|memory\s+usage|ram\s+usage)\b",
        lower,
    ):
        return IntentMatch("linux.memory.status", {}, "memory status")

    # Cloud — session Google Drive
    if re.search(
        r"\b(?:sign\s*out|logout|log\s*out|disconnect)\b.+\b(?:cloud|g\s*-?\s*drive|google\s*drive)\b|"
        r"\b(?:cloud|g\s*-?\s*drive|google\s*drive)\b.+\b(?:sign\s*out|logout|log\s*out|disconnect)\b",
        lower,
    ):
        return IntentMatch("cloud.logout", {}, "sign out of Cloud")
    if re.search(
        r"\b(?:cloud|g\s*-?\s*drive|google\s*drive)\b.+\bstatus\b|"
        r"\b(?:is\s+)?(?:cloud|g\s*-?\s*drive)\b.+\b(?:connected|mounted|signed\s*in)\b",
        lower,
    ):
        return IntentMatch("cloud.status", {}, "Cloud status")
    if re.search(
        r"\b(?:open|launch|connect|mount|start)\b.+\b(?:cloud|g\s*-?\s*drive|google\s*drive)\b|"
        r"\b(?:cloud|g\s*-?\s*drive|google\s*drive)\b.+\b(?:open|login|sign\s*in|connect)\b|"
        r"^\s*(?:open\s+)?cloud\s*$",
        lower,
    ):
        return IntentMatch("cloud.open", {}, "open Cloud")

    # Open My Files / Downloads / … in the file manager (before path queries)
    m = re.search(
        r"\b(?:open|show|launch)\b.+\b(?:file\s*manager|my\s*files|files\s*app)\b|"
        r"\b(?:open|show|launch)\b\s+(?:the\s+)?files\b|"
        r"\b(?:open|show)\b.+\b(?P<place>downloads?|documents?|photos?|pictures?|"
        r"videos?|movies?|personal|desktop|home\s+folder|my\s+home)\b|"
        r"\b(?:go\s+to|open)\b\s+(?P<place2>downloads?|documents?|photos?|personal)\b",
        lower,
    )
    if m and not re.search(r"\b(install|uninstall|remove|purge|apt)\b", lower):
        raw_place = (m.groupdict().get("place") or m.groupdict().get("place2") or "home")
        raw_place = raw_place.strip()
        if re.search(r"file\s*manager|my\s*files|files\s*app|home", raw_place) or (
            "file manager" in lower or "my files" in lower
        ):
            place = "home"
        elif raw_place.startswith("download"):
            place = "downloads"
        elif raw_place.startswith("document"):
            place = "documents"
        elif raw_place.startswith("photo") or raw_place.startswith("picture"):
            place = "photos"
        elif raw_place.startswith("video") or raw_place.startswith("movie"):
            place = "videos"
        elif raw_place.startswith("personal"):
            place = "personal"
        elif raw_place.startswith("desktop"):
            place = "desktop"
        else:
            place = "home"
        # "open home folder" as path query uses linux.system.home when asking where —
        # but "open my home" / file manager → open_place
        if not re.search(r"\b(where|which|what|path)\b", lower):
            return IntentMatch(
                "files.open_place",
                {"place": place},
                f"open {place}",
            )

    # Home folder path (before generic system info)
    if re.search(
        r"\b(home\s+folder|home\s+directory|homedir|my\s+home)\b|"
        r"\bwhich\s+is\s+my\s+home\b|"
        rf"\b{_ASK}\b.*\bhome\s+(folder|directory|dir|path)\b|"
        r"\bwhere\s+is\s+my\s+home\b",
        lower,
    ):
        return IntentMatch("linux.system.home", {}, "home folder")

    # Hardware / System Information (CPU, RAM, GPU, disks) — before thin OS info
    if re.search(
        r"\b("
        r"system\s+information|system\s+info|hardware\s+(?:info|details|report|specs?)|"
        r"device\s+specs?|pc\s+specs?|my\s+specs?|machine\s+specs?|"
        r"about\s+this\s+(?:pc|computer|machine|laptop|device)|"
        r"what(?:'s|\s+is)\s+(?:my\s+)?(?:cpu|ram|gpu|hardware)|"
        r"show\s+(?:my\s+)?hardware|hardware\s+summary"
        r")\b",
        lower,
    ):
        return IntentMatch(
            "linux.system.hardware_report",
            {},
            "system information (hardware)",
        )

    # Thin OS / kernel only
    if re.search(
        r"\b(os\s+info|kernel\s+version|what\s+os|which\s+distro)\b|"
        rf"\b{_ASK}\b.*\b(os|distro|hostname|kernel)\b",
        lower,
    ):
        return IntentMatch("linux.system.info", {}, "system info")

    # Network interfaces
    if re.search(
        r"\b(network\s+interfaces?|ip\s+addresses?|show\s+ips?|list\s+interfaces?)\b|"
        rf"\b{_ASK}\b.*\b(ip\s+address|interfaces?)\b",
        lower,
    ):
        return IntentMatch("linux.network.interfaces", {}, "network interfaces")

    # Listening ports
    if re.search(r"\b(listening\s+ports?|open\s+ports?|ports?\s+in\s+use)\b", lower):
        return IntentMatch("linux.network.listening", {}, "listening ports")

    # Who / users
    if re.search(r"\b(who\s+is\s+logged\s+in|logged[\s-]?in\s+users?)\b", lower):
        return IntentMatch("linux.users.who", {}, "who")
    if re.search(r"\b(list\s+users|local\s+users|user\s+accounts)\b", lower):
        return IntentMatch("linux.users.list", {}, "list users")

    # apt search
    m = re.search(
        r"\b(?:search|find)\s+(?:apt\s+)?(?:packages?\s+)?(?:for\s+)?(?P<q>.+)$",
        lower,
    )
    if m and re.search(r"\b(apt|package|packages)\b", lower):
        q = m.group("q").strip(" .")
        q = re.sub(r"^(packages?\s+named\s+|package\s+)", "", q).strip()
        if q and len(q) < 80:
            return IntentMatch(
                "linux.packages.search",
                {"query": q, "limit": 30},
                f"search packages {q}",
            )

    # apt list installed
    if re.search(r"\b(list\s+installed\s+packages|installed\s+packages)\b", lower):
        return IntentMatch("linux.packages.list_installed", {"limit": 40}, "list packages")

    # fix / repair failed install (libreoffice, dpkg) → hardened apt install
    m = re.search(
        r"\b(?:fix|repair|retry|debug)\b.*\b(?:install(?:ing|ation)?|dpkg|apt)\b.*\b(?P<p>libreoffice|office|writer|calc|impress)\b",
        lower,
    )
    if not m:
        m = re.search(
            r"\b(?:fix|repair|retry)\b.*\b(?P<p>libreoffice|office)\b",
            lower,
        )
    if m:
        pkg = m.group("p").strip()
        if pkg in {"office", "writer", "calc", "impress"}:
            pkg = "libreoffice" if pkg == "office" else f"libreoffice-{pkg}"
        return IntentMatch(
            "linux.packages.install",
            {"packages": pkg, "max_tries": 10},
            f"install {pkg} (retry)",
        )

    # PicoSurf — GitHub .deb (dpkg name pico-surf; works alongside Brave/Firefox)
    if re.search(
        r"\b(?:reinstall|upgrade|update)\b.+\b(?:pico\s*-?\s*surf|picosurf)\b"
        r"|\b(?:pico\s*-?\s*surf|picosurf)\b.+\b(?:reinstall|upgrade|update)\b"
        r"|\b(?:install|get|add)\b.+\b(?:latest\s+)?(?:pico\s*-?\s*surf|picosurf)\b"
        r"|\b(?:pico\s*-?\s*surf|picosurf)\b.+\b(?:install|get|add)\b",
        lower,
    ) and not re.search(r"\b(uninstall|remove|purge)\b", lower):
        force = bool(
            re.search(r"\b(reinstall|upgrade|update|latest)\b", lower)
        )
        return IntentMatch(
            "linux.packages.install",
            {"packages": "picosurf", "max_tries": 10, "force": force},
            "reinstall PicoSurf (.deb)" if force else "install PicoSurf (.deb)",
        )
    if re.search(
        r"\b(?:uninstall|remove|purge)\b.+\b(?:pico\s*-?\s*surf|picosurf)\b"
        r"|\b(?:pico\s*-?\s*surf|picosurf)\b.+\b(?:uninstall|remove|purge)\b",
        lower,
    ):
        purge = bool(re.search(r"\bpurge\b", lower))
        return IntentMatch(
            "linux.packages.remove",
            {"packages": "picosurf", "purge": purge},
            f"{'purge' if purge else 'uninstall'} PicoSurf",
        )

    # Goose CLI — official download_cli.sh (not apt); used by Deep Agent
    _goose = r"(?:block[-_\s]+)?goose(?:\s*-?\s*cli)?"
    if re.search(
        rf"\b(?:reinstall|upgrade|update)\b.+\b{_goose}\b"
        rf"|\b{_goose}\b.+\b(?:reinstall|upgrade|update)\b"
        rf"|\b(?:install|get|add)\b.+\b(?:latest\s+)?{_goose}\b"
        rf"|\b{_goose}\b.+\b(?:install|get|add)\b",
        lower,
    ) and not re.search(r"\b(uninstall|remove|purge)\b", lower):
        force = bool(
            re.search(r"\b(reinstall|upgrade|update|latest)\b", lower)
        )
        return IntentMatch(
            "linux.packages.install",
            {"packages": "goose", "max_tries": 10, "force": force},
            "reinstall Goose CLI" if force else "install Goose CLI",
        )
    if re.search(
        rf"\b(?:uninstall|remove|purge)\b.+\b{_goose}\b"
        rf"|\b{_goose}\b.+\b(?:uninstall|remove|purge)\b",
        lower,
    ):
        purge = bool(re.search(r"\bpurge\b", lower))
        return IntentMatch(
            "linux.packages.remove",
            {"packages": "goose", "purge": purge},
            f"{'purge' if purge else 'uninstall'} Goose CLI",
        )

    # apt uninstall / remove
    m = re.search(
        r"\b(?:apt(?:-get)?\s+)?(?:uninstall|remove|purge)\s+(?:the\s+)?(?:package\s+)?"
        r"(?P<p>[a-z0-9][a-z0-9.+_-]*(?:\s+[a-z0-9][a-z0-9.+_-]*)*)",
        lower,
    )
    if m and re.search(r"\b(uninstall|remove|purge|apt)\b", lower):
        raw = m.group("p").strip()
        stop = {
            "is",
            "please",
            "now",
            "again",
            "for",
            "me",
            "it",
            "this",
            "that",
            "with",
            "from",
            "and",
            "or",
            "the",
            "a",
            "an",
            "package",
            "packages",
            "failing",
            "failed",
        }
        parts: list[str] = []
        for tok in raw.split():
            if tok in stop:
                break
            parts.append(tok)
        pkgs = " ".join(parts).strip()
        if pkgs and not re.search(r"\b(service|file|folder|directory)\b", lower):
            purge = bool(re.search(r"\bpurge\b", lower))
            return IntentMatch(
                "linux.packages.remove",
                {"packages": pkgs, "purge": purge},
                f"{'purge' if purge else 'uninstall'} {pkgs}",
            )

    # apt install (stop before "is failing", "please", etc.)
    m = re.search(
        r"\b(?:apt(?:-get)?\s+)?install\s+(?:the\s+)?(?:package\s+)?"
        r"(?P<p>[a-z0-9][a-z0-9.+_-]*(?:\s+[a-z0-9][a-z0-9.+_-]*)*)",
        lower,
    )
    if m and re.search(r"\b(install|apt)\b", lower):
        raw = m.group("p").strip()
        stop = {
            "is",
            "are",
            "was",
            "please",
            "now",
            "again",
            "for",
            "me",
            "it",
            "this",
            "that",
            "with",
            "from",
            "and",
            "or",
            "on",
            "to",
            "the",
            "a",
            "an",
            "failing",
            "failed",
            "error",
            "broken",
        }
        parts: list[str] = []
        for tok in raw.split():
            if tok in stop:
                break
            parts.append(tok)
        pkgs = " ".join(parts).strip()
        if pkgs:
            return IntentMatch(
                "linux.packages.install",
                {"packages": pkgs, "max_tries": 10},
                f"install {pkgs}",
            )

    # service status / start / stop / restart
    m = re.search(
        r"\b(?P<act>start|stop|restart|status)\s+(?:the\s+)?(?P<name>[a-z0-9][a-z0-9_.@-]*)\s+service\b",
        lower,
    )
    if not m:
        m = re.search(
            r"\b(?:service\s+)(?P<name>[a-z0-9][a-z0-9_.@-]*)\s+(?P<act>start|stop|restart|status)\b",
            lower,
        )
    if m:
        act = m.group("act")
        name = m.group("name")
        tool = {
            "status": "linux.service.status",
            "start": "linux.service.start",
            "stop": "linux.service.stop",
            "restart": "linux.service.restart",
        }[act]
        return IntentMatch(tool, {"name": name}, f"{act} service {name}")

    if re.search(r"\b(list\s+services|running\s+services)\b", lower):
        running = bool(re.search(r"\brunning\b", lower))
        return IntentMatch(
            "linux.service.list",
            {"running_only": running, "limit": 50},
            "list services",
        )

    # processes
    if re.search(r"\b(list\s+processes|show\s+processes|process\s+list|top\s+processes)\b", lower):
        return IntentMatch("linux.process.list", {"limit": 40}, "list processes")

    return None
