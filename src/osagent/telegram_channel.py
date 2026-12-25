"""Optional Telegram DM channel → PicoSoul agent (stdlib + httpx if available).

Config lives under writable_state_dir/telegram.json (Settings UI).
Security: disabled by default; only numeric allowlisted user IDs are accepted.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from osagent.paths import writable_state_dir

API = "https://api.telegram.org"
_OFFSET_NAME = "telegram_offset.json"
_CFG_NAME = "telegram.json"


@dataclass
class TelegramConfig:
    enabled: bool = False
    bot_token: str = ""
    # Numeric Telegram user IDs only (strings for JSON friendliness)
    allow_from: list[str] = field(default_factory=list)
    # ASK-level tools (apt install) auto-approved for allowlisted senders.
    # DESTRUCTIVE tools require allow_destructive=true.
    allow_destructive: bool = False
    # Max chars in a reply message (Telegram hard limit ~4096)
    max_reply_chars: int = 3500

    def token_ok(self) -> bool:
        t = (self.bot_token or "").strip()
        return bool(t) and ":" in t and len(t) > 20

    def allow_set(self) -> set[str]:
        out: set[str] = set()
        for raw in self.allow_from:
            s = str(raw).strip()
            if s.startswith("telegram:"):
                s = s.split(":", 1)[1].strip()
            if s.startswith("tg:"):
                s = s.split(":", 1)[1].strip()
            if s.isdigit():
                out.add(s)
        return out

    def ready(self) -> bool:
        return self.enabled and self.token_ok() and bool(self.allow_set())


def config_path() -> Path:
    return writable_state_dir() / _CFG_NAME


def load_telegram_config() -> TelegramConfig:
    path = config_path()
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, json.JSONDecodeError):
            data = {}
    allow = data.get("allow_from") or data.get("allowFrom") or []
    if isinstance(allow, str):
        allow = [x.strip() for x in re.split(r"[\s,;]+", allow) if x.strip()]
    if not isinstance(allow, list):
        allow = []
    # Env fallback for token (never required)
    import os

    token = str(data.get("bot_token") or data.get("botToken") or "").strip()
    if not token:
        token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    return TelegramConfig(
        enabled=bool(data.get("enabled", False)),
        bot_token=token,
        allow_from=[str(x) for x in allow],
        allow_destructive=bool(data.get("allow_destructive", False)),
        max_reply_chars=int(data.get("max_reply_chars") or 3500),
    )


def save_telegram_config(cfg: TelegramConfig) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "enabled": bool(cfg.enabled),
        "bot_token": (cfg.bot_token or "").strip(),
        "allow_from": list(cfg.allow_set()),
        "allow_destructive": bool(cfg.allow_destructive),
        "max_reply_chars": int(cfg.max_reply_chars),
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _mask_token(token: str) -> str:
    t = (token or "").strip()
    if len(t) < 12:
        return "••••" if t else ""
    return t[:6] + "…" + t[-4:]


def telegram_snapshot(*, reveal_secrets: bool = False) -> dict[str, Any]:
    cfg = load_telegram_config()
    return {
        "enabled": cfg.enabled,
        "bot_token": cfg.bot_token if reveal_secrets else _mask_token(cfg.bot_token),
        "bot_token_set": cfg.token_ok(),
        "allow_from": sorted(cfg.allow_set()),
        "allow_destructive": cfg.allow_destructive,
        "ready": cfg.ready(),
        "path": str(config_path()),
        "hint": (
            "Create a bot with @BotFather, paste the token, add your numeric "
            "Telegram user id to allow_from, then Enable. Restart the agent "
            "(or keep it running — it reloads config each poll cycle)."
        ),
    }


def set_telegram(payload: dict[str, Any]) -> dict[str, Any]:
    cur = load_telegram_config()
    if "enabled" in payload:
        cur.enabled = bool(payload.get("enabled"))
    if "allow_destructive" in payload:
        cur.allow_destructive = bool(payload.get("allow_destructive"))
    if "max_reply_chars" in payload:
        try:
            cur.max_reply_chars = max(500, min(4000, int(payload.get("max_reply_chars"))))
        except (TypeError, ValueError):
            pass
    if "bot_token" in payload:
        tok = str(payload.get("bot_token") or "").strip()
        # Keep existing when UI sends masked / blank
        if tok and "…" not in tok and not tok.startswith("••••"):
            cur.bot_token = tok
    if "allow_from" in payload:
        raw = payload.get("allow_from")
        if isinstance(raw, str):
            items = [x.strip() for x in re.split(r"[\s,;]+", raw) if x.strip()]
        elif isinstance(raw, list):
            items = [str(x).strip() for x in raw if str(x).strip()]
        else:
            items = []
        cur.allow_from = items
    path = save_telegram_config(cur)
    if cur.enabled and not cur.token_ok():
        return {
            "ok": False,
            "message": "Enabled but bot token is missing/invalid.",
            "path": str(path),
            "telegram": telegram_snapshot(reveal_secrets=False),
        }
    if cur.enabled and not cur.allow_set():
        return {
            "ok": False,
            "message": "Enabled but allow_from is empty — add your numeric Telegram user id.",
            "path": str(path),
            "telegram": telegram_snapshot(reveal_secrets=False),
        }
    state = "enabled" if cur.enabled else "disabled"
    return {
        "ok": True,
        "message": f"Telegram {state}. Agent picks this up within ~30s (or restart).",
        "path": str(path),
        "telegram": telegram_snapshot(reveal_secrets=False),
    }


def _http_json(method: str, token: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{API}/bot{token}/{method}"
    data = None
    headers = {}
    if params is not None:
        data = json.dumps(params).encode("utf-8")
        headers["Content-Type"] = "application/json"
    # Prefer httpx if present (payload vendor)
    try:
        import httpx

        with httpx.Client(timeout=45.0) as client:
            if data is None:
                r = client.get(url)
            else:
                r = client.post(url, content=data, headers=headers)
            return r.json()
    except Exception:
        pass
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return {"ok": False, "description": body[:300]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "description": str(exc)}


def _load_offset() -> int:
    path = writable_state_dir() / _OFFSET_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data.get("offset") or 0)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return 0


def _save_offset(offset: int) -> None:
    path = writable_state_dir() / _OFFSET_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"offset": int(offset)}) + "\n", encoding="utf-8")
    except OSError:
        pass


def _chunk_text(text: str, limit: int) -> list[str]:
    text = (text or "").strip() or "(empty)"
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    buf = text
    while buf:
        parts.append(buf[:limit])
        buf = buf[limit:]
    return parts[:8]  # hard cap flood


class TelegramBridge:
    """Long-poll getUpdates loop; invokes on_message(text) → reply string."""

    def __init__(
        self,
        *,
        on_message: Callable[[str], str],
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self._on_message = on_message
        self._on_log = on_log or (lambda _m: None)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.running:
            return True
        cfg = load_telegram_config()
        if not cfg.ready():
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="picosoul-telegram",
            daemon=True,
        )
        self._thread.start()
        self._on_log("telegram: listening for allowlisted DMs")
        return True

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.0)
        self._thread = None

    def _loop(self) -> None:
        offset = _load_offset()
        while not self._stop.is_set():
            cfg = load_telegram_config()
            if not cfg.ready():
                self._on_log("telegram: disabled or incomplete config — pausing")
                # Sleep and re-check so Settings enable works without agent restart
                self._stop.wait(15.0)
                continue
            token = cfg.bot_token.strip()
            allow = cfg.allow_set()
            try:
                resp = _http_json(
                    "getUpdates",
                    token,
                    {
                        "offset": offset,
                        "timeout": 25,
                        "allowed_updates": ["message"],
                    },
                )
            except Exception as exc:  # noqa: BLE001
                self._on_log(f"telegram: poll error {exc}")
                self._stop.wait(5.0)
                continue
            if not resp.get("ok"):
                desc = str(resp.get("description") or "getUpdates failed")[:200]
                self._on_log(f"telegram: API {desc}")
                self._stop.wait(10.0)
                continue
            for upd in resp.get("result") or []:
                if not isinstance(upd, dict):
                    continue
                try:
                    uid = int(upd.get("update_id") or 0)
                    offset = max(offset, uid + 1)
                    _save_offset(offset)
                except (TypeError, ValueError):
                    continue
                msg = upd.get("message") or {}
                if not isinstance(msg, dict):
                    continue
                chat = msg.get("chat") or {}
                sender = msg.get("from") or {}
                if not isinstance(chat, dict) or not isinstance(sender, dict):
                    continue
                # DMs only (private)
                if str(chat.get("type") or "") != "private":
                    continue
                sid = str(sender.get("id") or "")
                if sid not in allow:
                    self._on_log(f"telegram: ignored sender {sid}")
                    continue
                text = str(msg.get("text") or "").strip()
                if not text:
                    self._reply(
                        token,
                        int(chat["id"]),
                        "Send a text command (e.g. install picosurf, disk free).",
                    )
                    continue
                chat_id = int(chat["id"])
                self._on_log(f"telegram: ← {text[:80]}")
                try:
                    reply = self._on_message(text)
                except Exception as exc:  # noqa: BLE001
                    reply = f"Error: {exc}"
                for part in _chunk_text(reply, cfg.max_reply_chars):
                    self._reply(token, chat_id, part)
            # brief yield when empty
            if not (resp.get("result") or []):
                self._stop.wait(0.3)

    def _reply(self, token: str, chat_id: int, text: str) -> None:
        _http_json(
            "sendMessage",
            token,
            {
                "chat_id": chat_id,
                "text": text[:4090],
                "disable_web_page_preview": True,
            },
        )


def make_telegram_ask(*, allow_destructive: bool) -> Callable[[str], str]:
    """Confirm callback for ToolRegistry when handling Telegram commands."""

    def ask(prompt: str) -> str:
        raw = prompt or ""
        low = raw.lower()
        # [y/N] is the destructive / close confirmation style (default No)
        if "destructive" in low or "[y/N]" in raw:
            return "y" if allow_destructive else "n"
        # ConfirmLevel.ASK (install etc.) — allow for trusted allowlisted users
        return "y"

    return ask
