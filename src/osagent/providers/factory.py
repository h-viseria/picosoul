"""Build the LLM provider from config."""

from __future__ import annotations

from osagent.config import AppConfig
from osagent.providers.anthropic import AnthropicProvider
from osagent.providers.base import LLMProvider
from osagent.providers.local_llama import LocalLlamaProvider
from osagent.providers.openai_compat import OpenAICompatProvider


def create_provider(cfg: AppConfig) -> LLMProvider:
    """Eager provider — raises if keys/model path config is invalid.

    Prefer create_provider_flexible() at agent startup so intent chat can run
    before a local GGUF is downloaded.
    """
    return _build_provider(cfg)


def create_provider_flexible(cfg: AppConfig) -> LLMProvider:
    """
    Startup helper: use a real provider when ready, else DeferredLLMProvider
    so install/find/… intents work without blocking on model download.
    """
    from osagent.model_download import model_available
    from osagent.providers.deferred import DeferredLLMProvider

    provider = (cfg.llm.provider or "local").strip().lower()
    if provider == "local":
        if model_available(cfg.llm.local.model_path):
            try:
                return LocalLlamaProvider(cfg)
            except Exception as exc:  # noqa: BLE001
                return DeferredLLMProvider(cfg, reason=f"local provider error: {exc}")
        return DeferredLLMProvider(cfg, reason="local GGUF not downloaded yet")

    if provider == "api":
        key = cfg.llm.api.resolve_api_key()
        if key:
            try:
                return _build_provider(cfg)
            except Exception as exc:  # noqa: BLE001
                return DeferredLLMProvider(cfg, reason=str(exc))
        return DeferredLLMProvider(cfg, reason="API key not set")

    if provider in {"anthropic", "claude"}:
        key = cfg.llm.anthropic.resolve_api_key()
        if key:
            try:
                return _build_provider(cfg)
            except Exception as exc:  # noqa: BLE001
                return DeferredLLMProvider(cfg, reason=str(exc))
        return DeferredLLMProvider(cfg, reason="Anthropic API key not set")

    return DeferredLLMProvider(cfg, reason=f"unknown provider {provider!r}")


def create_provider_now(cfg: AppConfig, *, interactive: bool = True) -> LLMProvider | None:
    """
    Activate a real provider now (used by DeferredLLMProvider on first chat).
    For local: may prompt to download the GGUF when interactive.
    """
    from osagent.model_download import ensure_local_model, model_available

    provider = (cfg.llm.provider or "local").strip().lower()
    if provider == "local":
        if not model_available(cfg.llm.local.model_path):
            # ensure_local_model prompts once when interactive; no download if declined
            ok = ensure_local_model(cfg, auto_yes=False)
            if not ok:
                return None
        return LocalLlamaProvider(cfg)

    # api / anthropic — build or raise
    _ = interactive
    return _build_provider(cfg)


def _build_provider(cfg: AppConfig) -> LLMProvider:
    provider = cfg.llm.provider
    if provider == "local":
        return LocalLlamaProvider(cfg)
    if provider == "api":
        api = cfg.llm.api
        key = api.resolve_api_key()
        if not key:
            raise RuntimeError(
                f"API provider selected but no key found. "
                f"Set {api.api_key_env} or llm.api.api_key in config."
            )
        return OpenAICompatProvider(
            base_url=api.base_url,
            model=api.model,
            api_key=key,
            max_tokens=cfg.llm.max_tokens,
            temperature=cfg.llm.temperature,
            label="api",
        )
    if provider in {"anthropic", "claude"}:
        ant = cfg.llm.anthropic
        key = ant.resolve_api_key()
        if not key:
            raise RuntimeError(
                f"Anthropic provider selected but no key found. "
                f"Set {ant.api_key_env} or llm.anthropic.api_key in config."
            )
        # Claude benefits from a bit more room for tool replies
        max_tokens = max(cfg.llm.max_tokens, 2048)
        return AnthropicProvider(
            api_key=key,
            model=ant.model,
            base_url=ant.base_url,
            max_tokens=max_tokens,
            temperature=cfg.llm.temperature,
            api_version=ant.api_version,
        )
    raise RuntimeError(
        f"Unknown llm.provider: {provider!r} "
        "(use 'local', 'api', or 'anthropic')"
    )
