"""Agent loop: deterministic intents + chat + TOOL protocol / native tools."""

from __future__ import annotations

import json
import re
from typing import Any

from osagent.agent.intents import looks_like_action_without_tool, match_intent
from osagent.config import AppConfig
from osagent.platform_info import HostOS
from osagent.providers.base import ChatMessage, LLMProvider
from osagent.tools.registry import ToolRegistry

# Models without reliable tool-calling can emit this line:
# TOOL files.list_dir {"path": "C:/Users"}
# Also accept bare TOOL name (no args) → treated as {}.
_TOOL_LINE = re.compile(
    r"TOOL\s+(?P<name>[a-zA-Z0-9_.-]+)(?:\s+(?P<args>\{.*\}))?",
    re.IGNORECASE | re.DOTALL,
)


def _extract_tool_call(content: str) -> tuple[str, str | None] | None:
    """Parse TOOL name {json} from model text (brace-aware)."""
    m = re.search(r"TOOL\s+([a-zA-Z0-9_.-]+)", content or "", re.I)
    if not m:
        return None
    name = m.group(1)
    rest = (content or "")[m.end() :].lstrip()
    if not rest.startswith("{"):
        return name, None
    depth = 0
    in_str = False
    esc = False
    for i, ch in enumerate(rest):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return name, rest[: i + 1]
    return name, None

SYSTEM_TEMPLATE = """You are OS Agent, a desktop / sysadmin assistant.
Host platform: {platform}

CRITICAL:
- To change the system you MUST call a tool. Never claim you acted unless a tool ran.
- With text tool mode, your ENTIRE reply must be exactly one line:
TOOL <tool_id> {{"param": value}}
- Only after tools run may you speak to the user in plain language.

Available tools:
{tool_list}

{routing_hints}
"""

_ROUTING_WINDOWS = """Routing hints (Windows):
- brightness N% → windows.display.set_brightness
- volume up/down → windows.volume.adjust; volume N% → windows.volume.set_percent
- reset/restore volume → windows.volume.reset
- tell/show battery|uptime|disk|brightness|volume → matching status tool
- system info / about this PC / hardware / my specs → windows.system.hardware_report
- CLI only: Win+V or 'start audio' / 'stop audio' for voice (not a tool)
- live facts / prices / news / "what is the current…" → web.fetch (LLM answers from page text). Never curl/grep.
- open site in browser → web.open; browser search UI → web.search
- desktop app → app.launch (detached; logs stay off this terminal); recent docs → files.open_recent
- open brave / libreoffice / writer / vlc / settings → app.launch or settings.open
- close / quit / kill brave / vlc / writer → app.close (asks confirmation, then stops the app)
- printers / display / bluetooth / volume / battery → windows.* tools
- deep agent (opt-in Goose): enable/disable deep agent; use deep agent <task>
- If no catalog tool fits → windows.powershell.run
"""

_ROUTING_LINUX = """Routing hints (Linux / Debian live / PicoSoul — never windows.* tools):
- Prefer catalog/intents over LLM for everyday admin (disk, packages, services, firewall, mounts, docker, health).
- live facts / prices (gold, FX) / news / comparisons / research / "what is the current…" → web.fetch {{"query":"…"}}. NEVER linux.shell.run curl/wget/grep for this.
- open website in browser → web.open; open search page for user to read → web.search
- system info / about this PC / hardware / my specs → linux.system.hardware_report (CPU, RAM, GPU, disks)
- OS/kernel only → linux.system.info; uptime / disk / memory → linux.system.uptime / linux.disk.free / linux.memory.status
- health / storage / memory / cpu reports → linux.system.health_report|storage_report|memory_report|cpu_report
- battery → linux.battery.status; bluetooth → linux.bluetooth.list; printers → linux.printers.*
- brightness / resolution / contrast → linux.display.* ONLY (not windows.display.*)
- volume / mute → linux.volume.* ONLY (wpctl/pactl; not windows.volume.*)
- apt search/list/install/remove/update/upgradable → linux.packages.*
- install/uninstall packages → linux.packages.install|remove (app installer + debug_loop on failure)
- install/uninstall PicoSurf → linux.packages.install|remove packages=picosurf (GitHub .deb; dpkg name pico-surf; reinstall/force for latest; OK with Brave)
- install/uninstall Goose CLI → linux.packages.install|remove packages=goose (GitHub tarball → ~/.local/bin; reinstall/force; purge drops ~/.config/goose)
- open my files / downloads / documents / photos → files.open_place (user $HOME layout; not /var/lib)
- open brave / firefox / picosurf / libreoffice / writer / calc / vlc / settings / terminal → app.launch or settings.open (detached; app logs stay off this terminal)
- close / quit / kill brave / vlc / writer / terminal → app.close (asks confirmation, then stops the app)
- open cloud / google drive / sign out of cloud → cloud.open|logout|status (session-only rclone mount; wiped on reboot)
- fix it / try again / still failing → retry last failed install/uninstall with debug_loop
- service status/start/stop/restart/list/failed → linux.service.*
- processes / top / kill → linux.process.* / linux.processes.top
- network interfaces / routes / ports / ping / dns / wifi / connectivity → linux.network.*
- firewall status → linux.firewall.status; mounts → linux.mounts.list; cron → linux.cron.list
- logs → linux.logs.tail or linux.logs.journal_search; docker ps → linux.docker.ps
- find recent/named files → files.find_recent / files.find_by_name
- users / who / last logins → linux.users.* / linux.users.last_logins
- inventory → system.inventory.status|capabilities|refresh
- which llm / what model / are you using gemini → system.llm.status (never inventory)
- deep agent (opt-in Goose): enable/disable deep agent; use deep agent <task> — only when enabled
- If no catalog tool fits → linux.shell.run {{"command":"...","rationale":"..."}}
- Destructive apt remove / kill / reboot / shutdown require confirmation.
- Bare-metal PicoSoul has real audio/backlight; only WSL lacks host hardware passthrough.
"""

# Tools whose result must be synthesized by the LLM (not dumped raw to the user).
_SYNTH_FROM_TOOL = frozenset({"web.fetch"})

_FORCE_TOOL_MSG = (
    "You claimed you would act but did not call a tool. "
    "Reply with ONLY one line, no other text:\n"
    'TOOL <tool_id> {"param": value}\n'
    "Pick the correct tool for the user's last request."
)

# Follow-ups after a failed install ("fix it", "still failing", …)
_RETRY_INSTALL = re.compile(
    r"^\s*(?:(?:can\s+you|please|pls)\s+)?"
    r"(?:"
    r"fix(?:\s+it)?(?:\s+please)?|"
    r"repair(?:\s+it)?|"
    r"retry(?:\s+it)?|"
    r"try\s+again|"
    r"debug(?:\s+it)?|"
    r"(?:it(?:'s|\s+is)?\s+)?(?:still\s+)?fail(?:ing|ed)|"
    r"same\s+error|"
    r"keep\s+trying|"
    r"install(?:\s+it)?\s+again|"
    r"do\s+it\s+again"
    r")\s*[.!]?\s*$",
    re.I,
)
_FAILING_INSTALL = re.compile(
    r"\b(?:install\w*\s+)?(?:is\s+)?fail(?:ing|ed)\b|\bdpkg\b.*\berror\b|"
    r"\bread[-\s]?only\b.*\blog\b|\boserror\b|\berror\s+code\s*\(?\s*2\s*\)?",
    re.I,
)


class Agent:
    def __init__(
        self,
        cfg: AppConfig,
        provider: LLMProvider,
        tools: ToolRegistry,
        platform_name: str,
    ) -> None:
        self.cfg = cfg
        self.provider = provider
        self.tools = tools
        self.platform_name = platform_name
        self.messages: list[ChatMessage] = [
            ChatMessage(role="system", content=self._system_prompt()),
        ]
        # When set, a successful LLM tool call may be saved as a learned intent
        self._learn_utterance: str | None = None
        # Last failed package op so "fix it" re-runs install or uninstall
        self._pending_install: str | None = None
        self._pending_install_error: str | None = None
        self._pending_pkg_op: str = "install"  # install | remove
        # Optional confirm callback (Telegram / non-TTY channels)
        self._confirm_ask: Any = None
        # True while answering a remote (Telegram) user who cannot see the desktop
        self.remote_session = False

    def _resolve_platform_tool(self, tool_id: str) -> str | None:
        """Map windows.* ↔ linux.* when the peer tool exists on this host."""
        if self.tools.get(tool_id):
            return tool_id
        host = self._host()
        if host == HostOS.LINUX and tool_id.startswith("windows."):
            alt = "linux." + tool_id[len("windows.") :]
            if self.tools.get(alt):
                return alt
        if host == HostOS.WINDOWS and tool_id.startswith("linux."):
            alt = "windows." + tool_id[len("linux.") :]
            if self.tools.get(alt):
                return alt
        return None

    def _host(self) -> HostOS:
        name = (self.platform_name or "").lower()
        if name == "linux":
            return HostOS.LINUX
        if name == "windows":
            return HostOS.WINDOWS
        if name in {"macos", "darwin"}:
            return HostOS.MACOS
        return HostOS.UNKNOWN

    def _system_prompt(self) -> str:
        # Local GGUFs have tight context — keep tool lines short so prompt fits in 4k.
        local = str(getattr(self.cfg.llm, "provider", "")).lower() == "local"
        max_desc = 48 if local else 90
        lines = []
        for tool in self.tools.list_tools():
            desc = (tool.description or "").replace("\n", " ").strip()
            if len(desc) > max_desc:
                desc = desc[: max_desc - 3] + "..."
            if local:
                lines.append(f"- {tool.id}")
            else:
                lines.append(f"- {tool.id}: {desc}")
        hints = _ROUTING_LINUX if self._host() == HostOS.LINUX else _ROUTING_WINDOWS
        return (
            SYSTEM_TEMPLATE.replace("{platform}", self.platform_name)
            .replace("{tool_list}", "\n".join(lines) if lines else "(none)")
            .replace("{routing_hints}", hints)
        )

    def _retry_package_from_context(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """If user asks to fix/retry a failed install/uninstall, return (tool_id, args)."""
        if self._host() != HostOS.LINUX:
            return None
        raw = (text or "").strip()
        if not raw:
            return None
        pending = (self._pending_install or "").strip()
        op = self._pending_pkg_op if self._pending_pkg_op in {"install", "remove"} else "install"
        tool_id = (
            "linux.packages.remove" if op == "remove" else "linux.packages.install"
        )
        if not self.tools.get(tool_id) and not self.tools.get("linux.packages.install"):
            return None

        def _pkgs_from_text() -> str:
            m = re.search(r"\b(libreoffice(?:-\w+)?|office)\b", raw, re.I)
            if m:
                return m.group(1).lower()
            return pending or "libreoffice"

        if _RETRY_INSTALL.match(raw):
            pkgs = pending or "libreoffice"
            if op == "remove" and self.tools.get("linux.packages.remove"):
                return "linux.packages.remove", {"packages": pkgs}
            return "linux.packages.install", {"packages": pkgs, "max_tries": 10}

        if _FAILING_INSTALL.search(raw) and (
            pending
            or re.search(r"\b(libreoffice|office|install|uninstall|remove|dpkg|apt|log)\b", raw, re.I)
        ):
            pkgs = _pkgs_from_text()
            if op == "remove" and self.tools.get("linux.packages.remove"):
                return "linux.packages.remove", {"packages": pkgs}
            return "linux.packages.install", {"packages": pkgs, "max_tries": 10}
        return None

    def _sync_llm_from_disk(self) -> None:
        """Pick up Settings → LLM changes without requiring a full agent restart."""
        try:
            from osagent.config import load_config
            from osagent.providers.factory import create_provider_flexible

            fresh = load_config()
            old, new = self.cfg.llm, fresh.llm
            changed = (
                (old.provider or "").lower() != (new.provider or "").lower()
                or old.api.model != new.api.model
                or old.api.base_url != new.api.base_url
                or old.api.api_key != new.api.api_key
                or old.anthropic.model != new.anthropic.model
                or old.anthropic.api_key != new.anthropic.api_key
                or old.local.model_path != new.local.model_path
                or old.local.model_name != new.local.model_name
            )
            if not changed:
                return
            prev = self.provider
            self.cfg.llm = new
            # Rebuild system prompt (local vs cloud tool verbosity)
            if self.messages and self.messages[0].role == "system":
                self.messages[0] = ChatMessage(
                    role="system", content=self._system_prompt()
                )
            self.provider = create_provider_flexible(self.cfg)
            stop = getattr(prev, "shutdown", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    pass
            print(f"  LLM config reloaded → {self.provider.describe()}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  (LLM reload skipped: {exc})", flush=True)

    def handle_user(self, text: str) -> str:
        self._sync_llm_from_disk()

        # Deep Agent (Goose) — opt-in only; never alters the normal path when unused
        try:
            from osagent.deep_agent import handle_deep_agent_control

            # Always re-read LLM from disk inside Deep Agent (cfg=None)
            deep_reply = handle_deep_agent_control(text, cfg=None)
        except Exception as exc:  # noqa: BLE001
            deep_reply = None
            if re.search(r"\bdeep\s*agent\b", text or "", re.I):
                deep_reply = f"[Deep Agent] Unavailable: {exc}"
        if deep_reply is not None:
            self.messages.append(ChatMessage(role="user", content=text))
            self.messages.append(ChatMessage(role="assistant", content=deep_reply))
            self._learn_utterance = None
            return deep_reply

        self.messages.append(ChatMessage(role="user", content=text))
        self._learn_utterance = None

        # 0) Follow-up: "fix it" / "still failing" after failed install/uninstall
        retry = self._retry_package_from_context(text)
        if retry:
            tool_id, retry_args = retry
            return self._execute_tool(
                tool_id,
                retry_args,
                assistant_note=f"TOOL {tool_id} {json.dumps(retry_args)}",
            )

        # 1) Reliable path for clear desktop commands (local models often skip tools)
        intent = match_intent(text, host=self._host())
        if intent:
            tool_id = self._resolve_platform_tool(intent.tool_id)
            if tool_id and self.tools.get(tool_id):
                # Learned hits: bump usage; do not re-learn
                if intent.label.startswith("learned"):
                    try:
                        from osagent.agent.learned_intents import bump_hit

                        bump_hit(text)
                    except Exception:
                        pass
                return self._execute_tool(
                    tool_id,
                    intent.args,
                    assistant_note=f"TOOL {tool_id} {json.dumps(intent.args)}",
                )
            # Known desktop intent but no tool on this OS — never fall through to LLM
            if intent.tool_id.startswith(("windows.", "linux.", "app.")):
                self._learn_utterance = None
                msg = (
                    f"No tool available for “{intent.label}” "
                    f"({intent.tool_id}) on this platform."
                )
                self.messages.append(ChatMessage(role="assistant", content=msg))
                return msg

        # 2) Model path — candidate for auto-learn if a safe tool succeeds
        self._learn_utterance = text
        result = self.provider.chat(
            self.messages,
            tools=self.tools.as_provider_specs(),
        )

        if result.tool_calls:
            return self._run_native_tools(result)

        content = result.content or ""
        parsed = _extract_tool_call(content)
        if parsed:
            return self._run_text_tool(parsed[0], parsed[1], content)

        # 3) Model talked about acting but issued no tool — force one retry
        if looks_like_action_without_tool(content):
            self.messages.append(ChatMessage(role="assistant", content=content))
            self.messages.append(ChatMessage(role="user", content=_FORCE_TOOL_MSG))
            retry = self.provider.chat(self.messages, tools=self.tools.as_provider_specs())
            if retry.tool_calls:
                return self._run_native_tools(retry)
            retry_content = retry.content or ""
            parsed = _extract_tool_call(retry_content)
            if parsed:
                return self._run_text_tool(parsed[0], parsed[1], retry_content)
            # Last resort: try intent again from original user text
            if intent and self.tools.get(intent.tool_id):
                return self._execute_tool(intent.tool_id, intent.args)
            fail = (
                "I described the action but failed to call a tool. "
                "Please retry, or use a clearer command like "
                "'set brightness to 10%'."
            )
            self._learn_utterance = None
            self.messages.append(ChatMessage(role="assistant", content=fail))
            return fail

        self._learn_utterance = None
        self.messages.append(ChatMessage(role="assistant", content=content))
        return content.strip() or "(empty model response)"

    def _user_facing_tool_reply(self, name: str, tr: Any) -> str:
        """Short reply from the tool itself — no second LLM round-trip."""
        msg = (tr.message or "").strip()
        data = tr.data if isinstance(getattr(tr, "data", None), dict) else {}
        items = data.get("result") if data else None
        if items is None and isinstance(data.get("candidates"), list):
            items = data.get("candidates")
        if isinstance(items, dict):
            items = [items]

        # Label-only catalog replies ("Battery status") → expand from JSON
        label_only = bool(msg) and "\n" not in msg and len(msg.split()) <= 5
        if label_only and isinstance(items, list) and items:
            try:
                from osagent.tools.catalog.loader import _format_catalog_message

                expanded = _format_catalog_message(name, msg, items)
                if expanded and expanded != msg:
                    return expanded
            except Exception:
                pass

        # Don't replace a successful open/folder message with a candidate dump
        if data.get("opened") or data.get("opened_folder"):
            if msg:
                return msg
        if msg.lower().startswith("opened"):
            return msg

        if isinstance(items, list) and items:
            if "\n" not in msg or not any(
                line.strip()[:1].isdigit() for line in msg.splitlines()[1:]
            ):
                lines: list[str] = []
                for i, it in enumerate(items[:30], 1):
                    if not isinstance(it, dict):
                        continue
                    path = str(it.get("path") or it.get("Path") or "")
                    when = it.get("last_write") or it.get("LastWriteTime") or ""
                    if path and when:
                        lines.append(f"{i}. {path}\n    modified {when}")
                    elif path:
                        lines.append(f"{i}. {path}")
                if lines:
                    header = msg.split("\n", 1)[0] if msg else f"{len(lines)} file(s)"
                    if header and "\\" not in header and "/" not in header:
                        header = f"{len(lines)} newest file(s)"
                    return header + ":\n" + "\n".join(lines)
        if msg:
            return msg
        return f"{'Done' if tr.ok else 'Failed'}: {name}"

    def _maybe_learn(self, name: str, args: dict[str, Any], *, ok: bool) -> None:
        if not ok or not self._learn_utterance:
            return
        if not getattr(self.cfg.agent, "learn_intents", True):
            self._learn_utterance = None
            return
        try:
            from osagent.agent.learned_intents import record_learned, should_learn_tool

            tool = self.tools.get(name)
            if should_learn_tool(tool, args, self._learn_utterance):
                if record_learned(self._learn_utterance, name, args, source="llm"):
                    print(
                        f"[learn] remembered intent → {name} "
                        f"for “{self._learn_utterance.strip()}”",
                        flush=True,
                    )
        except Exception:
            pass
        self._learn_utterance = None

    def _note_package_outcome(self, name: str, args: dict[str, Any], tr: Any) -> None:
        pkgs = str(args.get("packages") or "").strip()
        if name == "linux.packages.remove":
            self._pending_pkg_op = "remove"
        elif name == "linux.packages.install":
            self._pending_pkg_op = "install"
        if tr.ok:
            self._pending_install = None
            self._pending_install_error = None
            return
        if pkgs:
            self._pending_install = pkgs
        self._pending_install_error = (tr.message or "")[:500]

    def _rewrite_shell_scrape_to_fetch(
        self, name: str, args: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """If the model tried curl|grep for live facts, switch to web.fetch."""
        if name != "linux.shell.run":
            return name, args
        try:
            from osagent.tools.shell_safe import is_web_fact_scrape
        except Exception:
            return name, args
        command = str(args.get("command") or "")
        rationale = str(args.get("rationale") or "").strip()
        if not is_web_fact_scrape(command, rationale):
            return name, args
        query = rationale
        if not query:
            # Last user message is the natural query
            for msg in reversed(self.messages):
                if msg.role == "user" and (msg.content or "").strip():
                    query = (msg.content or "").strip()
                    break
        query = query or "current web fact"
        return "web.fetch", {"query": query}

    def _plain_answer_from_fetch(self, body: str) -> str:
        """Fallback when the local model echoes TOOL instead of answering."""
        clip = body.split("\n\n", 1)[-1].strip() if body else ""
        clip = re.sub(r"\s+", " ", clip)[:400].strip()
        return clip or "Fetched the page but could not extract a clear answer."

    def _strip_tool_echo(self, text: str) -> str:
        t = (text or "").strip()
        if not t:
            return ""
        # Drop fenced or bare TOOL lines local models often re-emit
        t = re.sub(r"```.*?```", " ", t, flags=re.DOTALL)
        t = _TOOL_LINE.sub(" ", t)
        t = re.sub(r"(?im)^\s*TOOL\b.*$", " ", t)
        return re.sub(r"\s+", " ", t).strip()

    def _synth_from_fetch(self, name: str, tr: Any, *, note: str) -> str | None:
        """Always ask the LLM to answer from web.fetch text."""
        if name not in _SYNTH_FROM_TOOL or not tr.ok:
            return None
        if isinstance(tr.data, dict) and tr.data.get("picosurf_research"):
            return None
        body = (tr.message or "")[:8000]
        self.messages.append(
            ChatMessage(
                role="user",
                content=(
                    "Fetched web text (for your answer only — do not dump raw HTML):\n"
                    f"{body}\n\n"
                    "IMPORTANT: Do NOT call tools. Do NOT write a TOOL line. "
                    "Reply in plain language only — one or two short sentences "
                    "answering the user's last question. Include units/currency when "
                    "relevant. If the text does not contain the answer, say you "
                    "could not find it."
                ),
            )
        )
        follow = self.provider.chat(self.messages, tools=None)
        reply = self._strip_tool_echo(follow.content or "")
        if (
            not reply
            or reply.upper().startswith("TOOL ")
            or (looks_like_action_without_tool(reply) and "TOOL" not in reply.upper())
        ):
            # One retry with a tighter prompt (common with small local models)
            self.messages.append(
                ChatMessage(
                    role="user",
                    content=(
                        "Still no plain answer. Write ONLY the price/rate or a short "
                        "failure sentence. No tools, no JSON, no TOOL keyword."
                    ),
                )
            )
            follow2 = self.provider.chat(self.messages, tools=None)
            reply = self._strip_tool_echo(follow2.content or "")
        if not reply or reply.upper().startswith("TOOL "):
            reply = self._plain_answer_from_fetch(body)
        self.messages.append(ChatMessage(role="assistant", content=reply))
        return reply

    def _prepare_llm_for_research(self) -> str | None:
        """Make sure PicoSurf can reach this agent's LLM. Returns an error or None."""
        from osagent.providers.deferred import DeferredLLMProvider
        from osagent.providers.local_llama import LocalLlamaProvider

        provider = self.provider
        if isinstance(provider, DeferredLLMProvider):
            if not provider.try_activate() or provider.inner is None:
                return "The AI model is not set up. Open LLM setup or type 'setup llm'."
            provider = provider.inner
        if isinstance(provider, LocalLlamaProvider):
            try:
                provider.ensure_server()
            except Exception as exc:  # noqa: BLE001
                return f"Could not start the local AI model: {exc}"
        return None

    def _run_tool(self, name: str, args: dict[str, Any], run_kwargs: dict[str, Any]) -> Any:
        if name == "web.fetch" and not self.remote_session and self._host() == HostOS.LINUX:
            handed_off = self._research_in_picosurf(args)
            if handed_off is not None:
                return handed_off
        return self.tools.run(name, args, **run_kwargs)

    def _research_in_picosurf(self, args: dict[str, Any]) -> Any:
        from osagent.agent_lock import owns_agent_lock
        from osagent.tools.base import ToolResult
        from osagent.tools.picosurf_research import open_research, research_binary, research_query

        query = research_query(args)
        # PicoSurf only talks to the interactive agent that holds the lock.
        if not query or not owns_agent_lock():
            return None
        binary = research_binary()
        if not binary:
            return None
        error = self._prepare_llm_for_research()
        if error:
            return ToolResult(ok=False, message=error)
        result = open_research(binary, query)
        return result if result.ok else None

    def _execute_tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        assistant_note: str | None = None,
    ) -> str:
        name, args = self._rewrite_shell_scrape_to_fetch(name, args)
        run_kwargs: dict[str, Any] = {
            "confirm_destructive": self.cfg.agent.confirm_destructive,
        }
        if self._confirm_ask is not None:
            run_kwargs["ask"] = self._confirm_ask
        tr = self._run_tool(name, args, run_kwargs)
        if name in {"linux.packages.install", "linux.packages.remove"}:
            self._note_package_outcome(name, args, tr)
            # Stream debug progress into transcript when present
            dbg = (tr.data or {}).get("debug") if isinstance(tr.data, dict) else None
            if isinstance(dbg, dict):
                for step in (dbg.get("steps") or [])[:12]:
                    if not isinstance(step, dict):
                        continue
                    self.messages.append(
                        ChatMessage(
                            role="assistant",
                            content=(
                                f"debug[{step.get('n')}] {step.get('action')}: "
                                f"{str(step.get('detail') or '')[:180]}"
                            ),
                        )
                    )
        self._maybe_learn(name, args, ok=bool(tr.ok))
        note = assistant_note or f"TOOL {name} {json.dumps(args)}"
        self.messages.append(ChatMessage(role="assistant", content=note))

        synth = self._synth_from_fetch(name, tr, note=note)
        if synth is not None:
            return synth

        # Fast path (default): action already finished — don't wait on another LLM call
        if not getattr(self.cfg.agent, "narrate_tools", False):
            reply = self._user_facing_tool_reply(name, tr)
            if (
                name in {"linux.packages.install", "linux.packages.remove"}
                and not tr.ok
                and self._pending_install
            ):
                reply = (
                    (reply or "").rstrip()
                    + "\nSay “fix it” to run debug_loop again "
                    f"({self._pending_pkg_op} {self._pending_install})."
                )
            self.messages.append(ChatMessage(role="assistant", content=reply))
            return reply

        tool_line = f"{name}: {tr.message}"
        if tr.data:
            raw = json.dumps(tr.data, ensure_ascii=True)
            if len(raw) > 800:
                raw = raw[:800] + "…"
            tool_line += f" | {raw}"

        self.messages.append(
            ChatMessage(
                role="user",
                content=(
                    f"Tool result:\n{tool_line}\n"
                    "Reply to the user in one or two short sentences. "
                    "If the tool failed, say so plainly."
                ),
            )
        )
        follow = self.provider.chat(self.messages, tools=None)
        if not tr.ok:
            reply = tr.message
        else:
            reply = (follow.content or tool_line).strip()
            if looks_like_action_without_tool(reply) and "TOOL" not in reply:
                reply = tr.message
        self.messages.append(ChatMessage(role="assistant", content=reply))
        return reply

    def _run_native_tools(self, result: Any) -> str:
        parts: list[str] = []
        if result.content:
            parts.append(result.content)
        summary_bits: list[str] = []
        any_ok = False
        last_fail = ""
        fetch_ok: Any = None
        researched = False
        for call in result.tool_calls:
            fn = call.get("function") or {}
            name = fn.get("name") or call.get("name") or ""
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            resolved = self._resolve_platform_tool(name) or name
            resolved, args = self._rewrite_shell_scrape_to_fetch(resolved, args)
            run_kwargs: dict[str, Any] = {
                "confirm_destructive": self.cfg.agent.confirm_destructive,
            }
            if self._confirm_ask is not None:
                run_kwargs["ask"] = self._confirm_ask
            if researched and resolved == "web.fetch":
                continue
            tr = self._run_tool(resolved, args, run_kwargs)
            if (tr.data or {}).get("picosurf_research"):
                researched = True
            if resolved in {"linux.packages.install", "linux.packages.remove"}:
                self._note_package_outcome(resolved, args, tr)
            if tr.ok:
                any_ok = True
                if self._learn_utterance:
                    self._maybe_learn(resolved, args, ok=True)
                if resolved in _SYNTH_FROM_TOOL and not (tr.data or {}).get("picosurf_research"):
                    fetch_ok = tr
            else:
                last_fail = tr.message
                if (
                    resolved in {"linux.packages.install", "linux.packages.remove"}
                    and self._pending_install
                ):
                    last_fail = (
                        (last_fail or "").rstrip()
                        + "\nSay “fix it” to run debug_loop again "
                        f"({self._pending_pkg_op} {self._pending_install})."
                    )
            summary_bits.append(self._user_facing_tool_reply(resolved, tr))
            line = f"{resolved}: {tr.message}"
            parts.append(line)

        if self._learn_utterance and not any_ok:
            self._learn_utterance = None

        if fetch_ok is not None:
            assistant_text = "\n".join(parts).strip()
            self.messages.append(ChatMessage(role="assistant", content=assistant_text))
            synth = self._synth_from_fetch("web.fetch", fetch_ok, note=assistant_text)
            if synth is not None:
                return synth

        # Fast path: return tool messages immediately
        if not getattr(self.cfg.agent, "narrate_tools", False):
            if not any_ok and last_fail:
                reply = last_fail
            else:
                reply = "\n".join(summary_bits).strip() or "Done."
            self.messages.append(ChatMessage(role="assistant", content=reply))
            return reply

        assistant_text = "\n".join(parts).strip()
        self.messages.append(ChatMessage(role="assistant", content=assistant_text))
        self.messages.append(
            ChatMessage(
                role="user",
                content=(
                    "Tool results:\n"
                    + "\n".join(summary_bits)
                    + "\nReply to the user in one or two short sentences. "
                    "If a tool failed, say so plainly — never claim it succeeded."
                ),
            )
        )
        follow = self.provider.chat(self.messages, tools=None)
        reply = (follow.content or assistant_text).strip()
        if not any_ok and last_fail:
            reply = last_fail
        self.messages.append(ChatMessage(role="assistant", content=reply))
        return reply

    def _run_text_tool(self, name: str, args_json: str | None, raw_content: str) -> str:
        raw = (args_json or "").strip() or "{}"
        try:
            args = json.loads(raw)
        except json.JSONDecodeError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        return self._execute_tool(name, args, assistant_note=raw_content)
