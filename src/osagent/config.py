"""Load TOML config with optional config.local.toml overlay."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from osagent.paths import config_dir, project_root, writable_state_dir


@dataclass
class LocalLLMConfig:
    # Default is 1.5B — 4B times out on weak CPUs (AMD E1 / 4GB). See docs/MODELS.md.
    model_path: str = "models/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"
    model_name: str = "Qwen2.5-1.5B-Instruct (Q4_K_M)"
    download_url: str = (
        "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/"
        "qwen2.5-1.5b-instruct-q4_k_m.gguf"
    )
    download_on_missing: bool = True
    host: str = "127.0.0.1"
    port: int = 8080
    # Context must be ≥4096 (agent tool catalog exceeds 2048)
    extra_args: str = "-c 4096 -ngl 0"
    api_path: str = "/v1/chat/completions"
    # Native OpenAI tools often 400 on llama.cpp with many/dotted tool ids.
    # False = use TEXT "TOOL name {json}" protocol (more reliable locally).
    native_tools: bool = False


@dataclass
class APILLMConfig:
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    api_key_env: str = "OPENAI_API_KEY"
    api_key: str = ""

    def resolve_api_key(self) -> str:
        if self.api_key.strip():
            return self.api_key.strip()
        return os.environ.get(self.api_key_env, "").strip()


@dataclass
class AnthropicLLMConfig:
    base_url: str = "https://api.anthropic.com"
    # Examples: claude-sonnet-4-5, claude-opus-4-1 — see Anthropic model docs
    model: str = "claude-sonnet-4-5"
    api_key_env: str = "ANTHROPIC_API_KEY"
    api_key: str = ""
    api_version: str = "2023-06-01"

    def resolve_api_key(self) -> str:
        if self.api_key.strip():
            return self.api_key.strip()
        return os.environ.get(self.api_key_env, "").strip()


# Shared context window (tokens). Used by local llama-server (-c), Goose
# (GOOSE_CONTEXT_LIMIT), and as the advertised limit for API/Anthropic sessions.
CONTEXT_SIZE_MIN = 4096
CONTEXT_SIZE_MAX = 131072
CONTEXT_SIZE_DEFAULT = 4096


def clamp_context_size(value: Any, *, default: int = CONTEXT_SIZE_DEFAULT) -> int:
    """Parse and clamp a context size to a safe token range."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = int(default)
    return max(CONTEXT_SIZE_MIN, min(CONTEXT_SIZE_MAX, n))


def context_size_from_extra_args(extra_args: str, *, default: int = CONTEXT_SIZE_DEFAULT) -> int:
    """Read -c / -c=N from llama extra_args when llm.context_size is unset."""
    parts = (extra_args or "").strip().split()
    i = 0
    while i < len(parts):
        if parts[i] == "-c" and i + 1 < len(parts):
            return clamp_context_size(parts[i + 1], default=default)
        if parts[i].startswith("-c="):
            return clamp_context_size(parts[i].split("=", 1)[1], default=default)
        i += 1
    return clamp_context_size(default)


@dataclass
class LLMConfig:
    provider: str = "local"  # local | api | anthropic
    max_tokens: int = 1024
    temperature: float = 0.2
    # Token context window shared by local server, cloud APIs (Goose), Anthropic.
    context_size: int = CONTEXT_SIZE_DEFAULT
    local: LocalLLMConfig = field(default_factory=LocalLLMConfig)
    api: APILLMConfig = field(default_factory=APILLMConfig)
    anthropic: AnthropicLLMConfig = field(default_factory=AnthropicLLMConfig)

    def resolved_context_size(self) -> int:
        return clamp_context_size(self.context_size)


@dataclass
class AgentConfig:
    confirm_destructive: bool = True
    platform: str = "auto"
    interactive: bool = True
    # After a tool runs, call the LLM again to rephrase the result.
    # False (default) = reply instantly with the tool message (much snappier).
    narrate_tools: bool = False
    # Build/refresh persistent app+device inventory on startup (background thread).
    inventory_on_startup: bool = True
    # When LLM successfully runs a safe tool for an unmatched phrase, remember it
    # for next time (config/learned_intents.json).
    learn_intents: bool = True


@dataclass
class FirstRunConfig:
    """Deterministic first-run app prompts (no LLM). Linux live / apt + portable."""

    enabled: bool = True
    ask_browser: bool = True
    ask_office: bool = True
    ask_pdf: bool = True
    ask_media: bool = True
    ask_photo: bool = True
    ask_defaults: bool = True


@dataclass
class VoiceCloudConfig:
    preset: str = "groq"  # groq | openrouter | gemini | custom
    protocol: str = "openai"  # openai | gemini
    base_url: str = "https://api.groq.com/openai/v1"
    model: str = "whisper-large-v3-turbo"
    api_key: str = ""
    api_key_env: str = "GROQ_API_KEY"
    language: str = "en"


@dataclass
class VoiceConfig:
    # Feature available; start with Win+V or typed "start audio"
    enabled: bool = True
    # local = on-device Moonshine; cloud = BYOK STT
    provider: str = "local"
    local_engine: str = "moonshine"  # moonshine | vosk (fallback)
    local_model: str = "small_streaming"
    model_path: str = "models/vosk-model-small-en-us-0.15"
    model_url: str = (
        "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
    )
    sample_rate: int = 16000
    # None = system default mic
    device: int | None = None
    cloud: VoiceCloudConfig = field(default_factory=VoiceCloudConfig)
    # Per-preset keys so switching Groq ↔ OpenRouter ↔ Gemini keeps each secret
    keys: dict[str, str] = field(default_factory=dict)

    def resolve_cloud_key(self, preset: str | None = None) -> str:
        name = (preset or self.cloud.preset or "custom").strip().lower() or "custom"
        stored = str(self.keys.get(name) or "").strip()
        if stored:
            return stored
        if (self.cloud.preset or "").strip().lower() == name:
            direct = (self.cloud.api_key or "").strip()
            if direct:
                return direct
        env_name = (self.cloud.api_key_env or "").strip()
        if env_name:
            found = os.environ.get(env_name, "").strip()
            if found:
                return found
        fallbacks = {
            "groq": "GROQ_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "custom": "OPENAI_API_KEY",
        }
        extra = fallbacks.get(name, "")
        if extra:
            found = os.environ.get(extra, "").strip()
            if found:
                return found
        if name == "gemini":
            return os.environ.get("GOOGLE_API_KEY", "").strip()
        return ""


@dataclass
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    first_run: FirstRunConfig = field(default_factory=FirstRunConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    raw: dict[str, Any] = field(default_factory=dict)


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in overlay.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_config(explicit: Path | None = None) -> AppConfig:
    cfg_dir = config_dir()
    primary = explicit or (cfg_dir / "config.toml")
    data = _load_toml(primary)
    if explicit is None:
        # Payload config.local.toml (may be on read-only squashfs)
        local_overlay = cfg_dir / "config.local.toml"
        if local_overlay.is_file():
            data = _deep_merge(data, _load_toml(local_overlay))
        # Persistence / writable override wins (USB can pin model without rebuilding ISO)
        try:
            state_overlay = writable_state_dir() / "config.local.toml"
        except OSError:
            state_overlay = Path()
        if state_overlay.is_file():
            data = _deep_merge(data, _load_toml(state_overlay))

    llm_raw = data.get("llm", {})
    local_raw = llm_raw.get("local", {})
    api_raw = llm_raw.get("api", {})
    anthropic_raw = llm_raw.get("anthropic", {})
    agent_raw = data.get("agent", {})

    default_local = LocalLLMConfig()
    local = LocalLLMConfig(
        model_path=str(local_raw.get("model_path", default_local.model_path)),
        model_name=str(local_raw.get("model_name", default_local.model_name)),
        download_url=str(local_raw.get("download_url", default_local.download_url)),
        download_on_missing=bool(
            local_raw.get("download_on_missing", default_local.download_on_missing)
        ),
        host=str(local_raw.get("host", "127.0.0.1")),
        port=int(local_raw.get("port", 8080)),
        extra_args=str(local_raw.get("extra_args", default_local.extra_args)),
        api_path=str(local_raw.get("api_path", "/v1/chat/completions")),
        native_tools=bool(local_raw.get("native_tools", default_local.native_tools)),
    )
    # Resolve relative model paths against project root
    model_path = Path(local.model_path)
    if not model_path.is_absolute():
        local.model_path = str((project_root() / model_path).resolve())

    api = APILLMConfig(
        base_url=str(api_raw.get("base_url", "https://api.openai.com/v1")).rstrip("/"),
        model=str(api_raw.get("model", "gpt-4o-mini")),
        api_key_env=str(api_raw.get("api_key_env", "OPENAI_API_KEY")),
        api_key=str(api_raw.get("api_key", "")),
    )

    default_anthropic = AnthropicLLMConfig()
    anthropic = AnthropicLLMConfig(
        base_url=str(
            anthropic_raw.get("base_url", default_anthropic.base_url)
        ).rstrip("/"),
        model=str(anthropic_raw.get("model", default_anthropic.model)),
        api_key_env=str(
            anthropic_raw.get("api_key_env", default_anthropic.api_key_env)
        ),
        api_key=str(anthropic_raw.get("api_key", "")),
        api_version=str(
            anthropic_raw.get("api_version", default_anthropic.api_version)
        ),
    )

    if "context_size" in llm_raw:
        context_size = clamp_context_size(llm_raw.get("context_size"))
    else:
        # Back-compat: older configs only had -c inside local.extra_args
        context_size = context_size_from_extra_args(local.extra_args)

    llm = LLMConfig(
        provider=str(llm_raw.get("provider", "local")).lower().strip(),
        max_tokens=int(llm_raw.get("max_tokens", 1024)),
        temperature=float(llm_raw.get("temperature", 0.2)),
        context_size=context_size,
        local=local,
        api=api,
        anthropic=anthropic,
    )
    agent = AgentConfig(
        confirm_destructive=bool(agent_raw.get("confirm_destructive", True)),
        platform=str(agent_raw.get("platform", "auto")).lower().strip(),
        interactive=bool(agent_raw.get("interactive", True)),
        narrate_tools=bool(agent_raw.get("narrate_tools", False)),
        inventory_on_startup=bool(agent_raw.get("inventory_on_startup", True)),
        learn_intents=bool(agent_raw.get("learn_intents", True)),
    )
    voice_raw = data.get("voice") or {}
    default_voice = VoiceConfig()
    device_raw = voice_raw.get("device", None)
    device: int | None
    if device_raw is None or device_raw == "":
        device = None
    else:
        device = int(device_raw)
    cloud_raw = voice_raw.get("cloud") or {}
    default_cloud = VoiceCloudConfig()
    keys_raw = voice_raw.get("keys") or {}
    keys: dict[str, str] = {}
    if isinstance(keys_raw, dict):
        keys = {str(k).strip().lower(): str(v) for k, v in keys_raw.items() if str(k).strip()}
    cloud = VoiceCloudConfig(
        preset=str(cloud_raw.get("preset", default_cloud.preset)).strip().lower()
        or default_cloud.preset,
        protocol=str(cloud_raw.get("protocol", default_cloud.protocol)).strip().lower()
        or default_cloud.protocol,
        base_url=str(cloud_raw.get("base_url", default_cloud.base_url)).rstrip("/"),
        model=str(cloud_raw.get("model", default_cloud.model)),
        api_key=str(cloud_raw.get("api_key", "")),
        api_key_env=str(cloud_raw.get("api_key_env", default_cloud.api_key_env)),
        language=str(cloud_raw.get("language", default_cloud.language) or "en"),
    )
    voice = VoiceConfig(
        enabled=bool(voice_raw.get("enabled", default_voice.enabled)),
        provider=str(voice_raw.get("provider", default_voice.provider)).strip().lower()
        or default_voice.provider,
        local_engine=str(
            voice_raw.get("local_engine", default_voice.local_engine)
        ).strip().lower()
        or default_voice.local_engine,
        local_model=str(
            voice_raw.get("local_model", default_voice.local_model)
        ).strip().lower()
        or default_voice.local_model,
        model_path=str(voice_raw.get("model_path", default_voice.model_path)),
        model_url=str(voice_raw.get("model_url", default_voice.model_url)),
        sample_rate=int(voice_raw.get("sample_rate", default_voice.sample_rate)),
        device=device,
        cloud=cloud,
        keys=keys,
    )
    fr_raw = data.get("first_run") or {}
    default_fr = FirstRunConfig()
    first_run = FirstRunConfig(
        enabled=bool(fr_raw.get("enabled", default_fr.enabled)),
        ask_browser=bool(fr_raw.get("ask_browser", default_fr.ask_browser)),
        ask_office=bool(fr_raw.get("ask_office", default_fr.ask_office)),
        ask_pdf=bool(fr_raw.get("ask_pdf", default_fr.ask_pdf)),
        ask_media=bool(fr_raw.get("ask_media", default_fr.ask_media)),
        ask_photo=bool(fr_raw.get("ask_photo", default_fr.ask_photo)),
        ask_defaults=bool(fr_raw.get("ask_defaults", default_fr.ask_defaults)),
    )
    return AppConfig(
        llm=llm, agent=agent, first_run=first_run, voice=voice, raw=data
    )
