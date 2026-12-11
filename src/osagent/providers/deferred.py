"""LLM provider that stays idle until a model/API is actually needed.

Intent-matched commands (install, find, disk, …) never call chat(), so the
agent can run without a downloaded GGUF. The first free-form utterance that
needs the model triggers download/setup prompts.
"""

from __future__ import annotations

import sys
from typing import Any

from osagent.config import AppConfig
from osagent.providers.base import ChatMessage, ChatResult, LLMProvider, ToolSpec


_NEED_LLM_HINT = (
    "That needs the LLM (not an intent command).\n"
    "Intent actions still work without a model — e.g. "
    "'install picosurf', 'find recent files', 'disk free', 'list tools'.\n"
    "To enable chat: Desktop → LLM setup, or type 'download model' / 'setup llm'."
)


class DeferredLLMProvider(LLMProvider):
    """Lazy wrapper: activate real local/api/anthropic provider on first chat()."""

    def __init__(self, cfg: AppConfig, *, reason: str = "llm not ready") -> None:
        self.cfg = cfg
        self._reason = reason
        self._inner: LLMProvider | None = None
        self._offer_failed = False

    def describe(self) -> str:
        if self._inner is not None:
            return self._inner.describe()
        return f"deferred ({self._reason}; intent-only until LLM ready)"

    @property
    def inner(self) -> LLMProvider | None:
        return self._inner

    def ready(self) -> bool:
        return self._inner is not None

    def try_activate(self, *, interactive: bool | None = None) -> bool:
        """Attempt to create the real provider (may download GGUF)."""
        if self._inner is not None:
            return True
        ask = sys.stdin.isatty() if interactive is None else bool(interactive)
        try:
            from osagent.providers.factory import create_provider_now

            self._inner = create_provider_now(self.cfg, interactive=ask)
            return self._inner is not None
        except Exception as exc:  # noqa: BLE001
            self._offer_failed = True
            self._reason = str(exc)[:160]
            print(f"  LLM not ready: {exc}", file=sys.stderr)
            return False

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
    ) -> ChatResult:
        if self._inner is None:
            ok = self.try_activate(interactive=sys.stdin.isatty())
            if not ok or self._inner is None:
                return ChatResult(content=_NEED_LLM_HINT, raw={"deferred": True})
        return self._inner.chat(messages, tools=tools)

    def shutdown(self) -> None:
        inner = self._inner
        if inner is None:
            return
        stop = getattr(inner, "shutdown", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                pass
