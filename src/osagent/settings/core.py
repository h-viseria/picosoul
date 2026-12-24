"""Shared settings backend (persistence under writable_state_dir)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from osagent.paths import writable_state_dir

SETTINGS_PORT = 8765
WALLPAPER_NAME = "wallpaper.png"

# Local GGUF presets (same as picosoul-setup-llm)
LLM_LOCAL_PRESETS: list[dict[str, str]] = [
    {
        "id": "qwen25-1.5b",
        "name": "Qwen2.5-1.5B-Instruct (Q4_K_M)",
        "file": "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
        "url": (
            "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/"
            "qwen2.5-1.5b-instruct-q4_k_m.gguf"
        ),
    },
    {
        "id": "qwen25-0.5b",
        "name": "Qwen2.5-0.5B-Instruct (Q4_K_M)",
        "file": "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf",
        "url": (
            "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/"
            "qwen2.5-0.5b-instruct-q4_k_m.gguf"
        ),
    },
    {
        "id": "llama32-1b",
        "name": "Llama-3.2-1B-Instruct (Q4_K_M)",
        "file": "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "url": (
            "https://huggingface.co/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/"
            "Llama-3.2-1B-Instruct-Q4_K_M.gguf"
        ),
    },
    {
        "id": "qwen35-4b",
        "name": "Qwen3.5-4B (Q4_K_M)",
        "file": "Qwen3.5-4B-Q4_K_M.gguf",
        "url": (
            "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main/"
            "Qwen3.5-4B-Q4_K_M.gguf"
        ),
    },
]

LLM_CLOUD_PRESETS: list[dict[str, str]] = [
    {
        "id": "gemini",
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-2.0-flash",
    },
    {
        "id": "groq",
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.1-8b-instant",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.2-3b-instruct:free",
    },
    {
        "id": "openai",
        "label": "OpenAI-compatible",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
]

VOICE_LOCAL_PRESETS: list[dict[str, str]] = [
    {
        "id": "tiny_streaming",
        "label": "Moonshine Tiny (fastest, weaker PCs)",
    },
    {
        "id": "small_streaming",
        "label": "Moonshine Small (recommended)",
    },
    {
        "id": "medium_streaming",
        "label": "Moonshine Medium (most accurate, more RAM)",
    },
]

VOICE_CLOUD_PRESETS: list[dict[str, str]] = [
    {
        "id": "groq",
        "label": "Groq",
        "protocol": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "whisper-large-v3-turbo",
        "api_key_env": "GROQ_API_KEY",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "protocol": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/whisper-1",
        "api_key_env": "OPENROUTER_API_KEY",
    },
    {
        "id": "gemini",
        "label": "Google Gemini",
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-transcribe-1",
        "api_key_env": "GEMINI_API_KEY",
    },
    {
        "id": "custom",
        "label": "Custom OpenAI-compatible",
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "whisper-1",
        "api_key_env": "OPENAI_API_KEY",
    },
]

# Native Anthropic Messages API (not OpenAI-compatible)
LLM_ANTHROPIC_PRESETS: list[dict[str, str]] = [
    {
        "id": "claude-sonnet-4-5",
        "label": "Claude Sonnet 4.5",
        "model": "claude-sonnet-4-5",
    },
    {
        "id": "claude-sonnet-4-0",
        "label": "Claude Sonnet 4",
        "model": "claude-sonnet-4-0",
    },
    {
        "id": "claude-opus-4-1",
        "label": "Claude Opus 4.1",
        "model": "claude-opus-4-1",
    },
    {
        "id": "claude-haiku-4-5",
        "label": "Claude Haiku 4.5",
        "model": "claude-haiku-4-5",
    },
]


def _state() -> Path:
    return writable_state_dir()


def _config_local() -> Path:
    return _state() / "config.local.toml"


def _models_dir() -> Path:
    env = (os.environ.get("OSAGENT_MODELS_DIR") or "").strip()
    if env:
        return Path(env)
    return _state() / "models"


def _wallpaper_path() -> Path:
    return _state() / WALLPAPER_NAME


def _mask_secret(value: str) -> str:
    v = (value or "").strip()
    if len(v) <= 8:
        return "••••" if v else ""
    return v[:4] + "…" + v[-4:]


def get_snapshot(*, reveal_secrets: bool = False) -> dict[str, Any]:
    """Full settings snapshot for UI / MCP / agent."""
    from osagent.config import load_config
    from osagent.defaults_apps import (
        CATEGORIES,
        choice_by_id,
        choice_installed,
        load_prefs,
    )

    cfg = load_config()
    prefs = load_prefs()
    categories: list[dict[str, Any]] = []
    for cat in CATEGORIES:
        choice_id = prefs.get(cat.id, cat.default_choice)
        ch = choice_by_id(cat, choice_id)
        categories.append(
            {
                "id": cat.id,
                "label": cat.label,
                "current": choice_id,
                "current_label": ch.label if ch else choice_id,
                "choices": [
                    {
                        "id": c.id,
                        "label": c.label,
                        "installed": choice_installed(c),
                        "hint": c.hint,
                        "apt": list(c.apt),
                    }
                    for c in cat.choices
                ],
            }
        )

    api_key = cfg.llm.api.api_key or ""
    ant_key = cfg.llm.anthropic.api_key or ""
    wall = _wallpaper_path()
    stock = Path("/usr/share/picosoul/wallpaper.png")
    return {
        "llm": {
            "provider": cfg.llm.provider,
            "context_size": cfg.llm.resolved_context_size(),
            "context_size_min": 4096,
            "context_size_max": 131072,
            "local": {
                "model_name": cfg.llm.local.model_name,
                "model_path": cfg.llm.local.model_path,
                "download_url": cfg.llm.local.download_url,
                "extra_args": cfg.llm.local.extra_args,
                "host": cfg.llm.local.host,
                "port": cfg.llm.local.port,
                "file_present": Path(cfg.llm.local.model_path).expanduser().is_file(),
            },
            "api": {
                "base_url": cfg.llm.api.base_url,
                "model": cfg.llm.api.model,
                "api_key": api_key if reveal_secrets else _mask_secret(api_key),
                "api_key_set": bool(api_key.strip()),
                "api_key_env": cfg.llm.api.api_key_env,
            },
            "anthropic": {
                "base_url": cfg.llm.anthropic.base_url,
                "model": cfg.llm.anthropic.model,
                "api_key": ant_key if reveal_secrets else _mask_secret(ant_key),
                "api_key_set": bool(ant_key.strip()),
                "api_key_env": cfg.llm.anthropic.api_key_env,
                "api_version": cfg.llm.anthropic.api_version,
            },
            "local_presets": LLM_LOCAL_PRESETS,
            "cloud_presets": LLM_CLOUD_PRESETS,
            "anthropic_presets": LLM_ANTHROPIC_PRESETS,
        },
        "voice": _voice_snapshot(cfg, reveal_secrets=reveal_secrets),
        "defaults": {"categories": categories, "path": str(_state() / "default_apps.json")},
        "desktop": {
            "wallpaper": str(wall) if wall.is_file() else (str(stock) if stock.is_file() else ""),
            "wallpaper_custom": wall.is_file(),
            "brand_blue": "#1565C0",
            "state_dir": str(_state()),
        },
        "system": {
            "state_dir": str(_state()),
            "config_local": str(_config_local()),
            "persistence_hint": "Settings live under /var/lib/picosoul (needs persistence).",
        },
        "telegram": _telegram_snapshot(reveal_secrets=reveal_secrets),
        "deep_agent": _deep_agent_snapshot(),
        "cloud": _cloud_snapshot(reveal_secrets=reveal_secrets),
    }


def _telegram_snapshot(*, reveal_secrets: bool = False) -> dict[str, Any]:
    try:
        from osagent.telegram_channel import telegram_snapshot

        return telegram_snapshot(reveal_secrets=reveal_secrets)
    except Exception as exc:  # noqa: BLE001
        return {
            "enabled": False,
            "ready": False,
            "error": str(exc),
            "hint": "Telegram channel unavailable.",
        }


def _parse_context_size(payload: dict[str, Any]) -> int:
    from osagent.config import CONTEXT_SIZE_DEFAULT, clamp_context_size, load_config

    raw = payload.get("context_size")
    if raw is None or str(raw).strip() == "":
        try:
            return load_config().llm.resolved_context_size()
        except Exception:
            return CONTEXT_SIZE_DEFAULT
    return clamp_context_size(raw)


def set_llm(payload: dict[str, Any]) -> dict[str, Any]:
    """Write config.local.toml for local or cloud LLM."""
    provider = str(payload.get("provider") or "local").strip().lower()
    context_size = _parse_context_size(payload)
    out = _config_local()
    out.parent.mkdir(parents=True, exist_ok=True)
    models = _models_dir()
    models.mkdir(parents=True, exist_ok=True)

    if provider in {"api", "cloud"}:
        preset_id = str(payload.get("preset") or "").strip()
        base = str(payload.get("base_url") or "").strip()
        model = str(payload.get("model") or "").strip()
        key = str(payload.get("api_key") or "").strip()
        for p in LLM_CLOUD_PRESETS:
            if p["id"] == preset_id:
                base = base or p["base_url"]
                model = model or p["model"]
                break
        if not base or not model:
            return {"ok": False, "message": "Need base_url and model for cloud LLM"}
        # Keep existing key if UI sent masked / empty and key already set
        if not key or "…" in key or key.startswith("••••"):
            try:
                from osagent.config import load_config

                existing = load_config().llm.api.api_key.strip()
                if existing:
                    key = existing
            except Exception:
                pass
        from osagent.settings.overlay import merge_overlay

        merge_overlay(
            {
                "llm": {
                    "provider": "api",
                    "context_size": context_size,
                    "api": {
                        "base_url": base,
                        "model": model,
                        "api_key": key,
                        "api_key_env": "OPENAI_API_KEY",
                    },
                }
            }
        )
        return {
            "ok": True,
            "message": (
                f"Cloud LLM saved ({model}, context {context_size}). "
                "Next chat picks it up automatically (or restart the agent)."
            ),
            "path": str(out),
            "context_size": context_size,
        }

    if provider in {"anthropic", "claude"}:
        preset_id = str(payload.get("preset") or "").strip()
        model = str(payload.get("model") or "").strip()
        key = str(payload.get("api_key") or "").strip()
        base = str(payload.get("base_url") or "").strip() or "https://api.anthropic.com"
        for p in LLM_ANTHROPIC_PRESETS:
            if p["id"] == preset_id:
                model = model or p["model"]
                break
        if not model:
            model = LLM_ANTHROPIC_PRESETS[0]["model"]
        if not key or "…" in key or key.startswith("••••"):
            try:
                from osagent.config import load_config

                existing = load_config().llm.anthropic.api_key.strip()
                if existing:
                    key = existing
            except Exception:
                pass
        if not key:
            return {
                "ok": False,
                "message": "Need an Anthropic API key (console.anthropic.com).",
            }
        from osagent.settings.overlay import merge_overlay

        merge_overlay(
            {
                "llm": {
                    "provider": "anthropic",
                    "context_size": context_size,
                    "anthropic": {
                        "base_url": base.rstrip("/"),
                        "model": model,
                        "api_key": key,
                        "api_key_env": "ANTHROPIC_API_KEY",
                        "api_version": "2023-06-01",
                    },
                }
            }
        )
        return {
            "ok": True,
            "message": (
                f"Anthropic Claude saved ({model}, context {context_size}). "
                "Next chat picks it up automatically (or restart the agent)."
            ),
            "path": str(out),
            "context_size": context_size,
        }

    # local
    preset_id = str(payload.get("preset") or "qwen25-1.5b").strip()
    preset = next((p for p in LLM_LOCAL_PRESETS if p["id"] == preset_id), LLM_LOCAL_PRESETS[0])
    name = str(payload.get("model_name") or preset["name"])
    file_name = str(payload.get("file") or preset["file"])
    url = str(payload.get("download_url") or preset["url"])
    path = models / file_name
    from osagent.settings.overlay import merge_overlay

    merge_overlay(
        {
            "llm": {
                "provider": "local",
                "context_size": context_size,
                "local": {
                    "model_name": name,
                    "model_path": path.as_posix(),
                    "download_url": url,
                    "download_on_missing": True,
                    "extra_args": f"-c {context_size} -ngl 0 -t 2",
                    "host": "127.0.0.1",
                    "port": 8080,
                    "native_tools": False,
                },
            }
        }
    )
    return {
        "ok": True,
        "message": (
            f"Local LLM saved → {path} (context {context_size}). "
            "Restart agent; download on next start if missing."
        ),
        "path": str(out),
        "model_path": str(path),
        "file_present": path.is_file(),
        "context_size": context_size,
    }


def _voice_snapshot(cfg: Any, *, reveal_secrets: bool = False) -> dict[str, Any]:
    voice = cfg.voice
    keys_out: dict[str, Any] = {}
    for preset in VOICE_CLOUD_PRESETS:
        pid = preset["id"]
        raw = str((voice.keys or {}).get(pid) or "").strip()
        if not raw and (voice.cloud.preset or "") == pid:
            raw = str(voice.cloud.api_key or "").strip()
        keys_out[pid] = {
            "api_key": raw if reveal_secrets else _mask_secret(raw),
            "api_key_set": bool(raw),
        }
    active_key = voice.resolve_cloud_key()
    return {
        "enabled": bool(voice.enabled),
        "provider": voice.provider or "local",
        "local_engine": voice.local_engine or "moonshine",
        "local_model": voice.local_model or "small_streaming",
        "sample_rate": voice.sample_rate,
        "cloud": {
            "preset": voice.cloud.preset,
            "protocol": voice.cloud.protocol,
            "base_url": voice.cloud.base_url,
            "model": voice.cloud.model,
            "language": voice.cloud.language,
            "api_key": active_key if reveal_secrets else _mask_secret(active_key),
            "api_key_set": bool(active_key),
            "api_key_env": voice.cloud.api_key_env,
        },
        "keys": keys_out,
        "local_presets": VOICE_LOCAL_PRESETS,
        "cloud_presets": VOICE_CLOUD_PRESETS,
    }


def _keep_secret(incoming: str, existing: str) -> str:
    text = (incoming or "").strip()
    if not text or "…" in text or text.startswith("••••"):
        return (existing or "").strip()
    return text


def set_voice(payload: dict[str, Any]) -> dict[str, Any]:
    """Save Voice STT settings. Cloud keys are kept per preset."""
    from osagent.config import load_config
    from osagent.settings.overlay import load_overlay, merge_overlay

    provider = str(payload.get("provider") or "local").strip().lower()
    if provider in {"api", "cloud"}:
        provider = "cloud"
    else:
        provider = "local"

    cfg = load_config()
    overlay = load_overlay()
    existing_voice = overlay.get("voice") if isinstance(overlay.get("voice"), dict) else {}
    existing_keys = {}
    if isinstance(existing_voice.get("keys"), dict):
        existing_keys = {
            str(k).strip().lower(): str(v)
            for k, v in existing_voice["keys"].items()
            if str(k).strip()
        }
    # Also keep keys already loaded from merged config
    for k, v in (cfg.voice.keys or {}).items():
        existing_keys.setdefault(str(k).strip().lower(), str(v))
    if cfg.voice.cloud.api_key.strip():
        existing_keys.setdefault(cfg.voice.cloud.preset, cfg.voice.cloud.api_key.strip())

    local_model = str(
        payload.get("local_model") or cfg.voice.local_model or "small_streaming"
    ).strip().lower()
    if local_model not in {p["id"] for p in VOICE_LOCAL_PRESETS}:
        local_model = "small_streaming"

    if provider == "local":
        merge_overlay(
            {
                "voice": {
                    "enabled": True,
                    "provider": "local",
                    "local_engine": "moonshine",
                    "local_model": local_model,
                    "sample_rate": int(cfg.voice.sample_rate or 16000),
                    "keys": existing_keys,
                    "cloud": {
                        "preset": cfg.voice.cloud.preset,
                        "protocol": cfg.voice.cloud.protocol,
                        "base_url": cfg.voice.cloud.base_url,
                        "model": cfg.voice.cloud.model,
                        "api_key": cfg.voice.cloud.api_key,
                        "api_key_env": cfg.voice.cloud.api_key_env,
                        "language": cfg.voice.cloud.language or "en",
                    },
                }
            }
        )
        return {
            "ok": True,
            "message": (
                f"Voice set to local Moonshine ({local_model}). "
                "Cloud keys were kept. Stop listening, then start again (Win+V)."
            ),
            "path": str(_config_local()),
        }

    preset_id = str(payload.get("preset") or "groq").strip().lower() or "groq"
    preset = next((p for p in VOICE_CLOUD_PRESETS if p["id"] == preset_id), None)
    protocol = str(payload.get("protocol") or (preset or {}).get("protocol") or "openai")
    protocol = protocol.strip().lower() or "openai"
    base = str(payload.get("base_url") or "").strip()
    model = str(payload.get("model") or "").strip()
    env_name = str((preset or {}).get("api_key_env") or "OPENAI_API_KEY")
    if preset and preset_id != "custom":
        base = base or preset["base_url"]
        model = model or preset["model"]
        protocol = preset["protocol"]
    if not base or not model:
        return {"ok": False, "message": "Need base URL and model for cloud voice."}

    incoming_key = str(payload.get("api_key") or "")
    stored = existing_keys.get(preset_id, "")
    if not stored and cfg.voice.cloud.preset == preset_id:
        stored = cfg.voice.cloud.api_key
    key = _keep_secret(incoming_key, stored)
    if not key:
        # Allow env-only setups, but tell the user if nothing is available
        env_key = ""
        try:
            import os

            env_key = os.environ.get(env_name, "").strip()
            if not env_key and preset_id == "gemini":
                env_key = os.environ.get("GOOGLE_API_KEY", "").strip()
        except Exception:
            env_key = ""
        if not env_key:
            return {
                "ok": False,
                "message": f"Need an API key for {preset_id} voice (or set {env_name}).",
            }
    if key:
        existing_keys[preset_id] = key

    merge_overlay(
        {
            "voice": {
                "enabled": True,
                "provider": "cloud",
                "local_engine": cfg.voice.local_engine or "moonshine",
                "local_model": local_model,
                "sample_rate": int(cfg.voice.sample_rate or 16000),
                "keys": existing_keys,
                "cloud": {
                    "preset": preset_id,
                    "protocol": protocol,
                    "base_url": base.rstrip("/"),
                    "model": model,
                    "api_key": key,
                    "api_key_env": env_name,
                    "language": str(payload.get("language") or cfg.voice.cloud.language or "en"),
                },
            }
        }
    )
    return {
        "ok": True,
        "message": (
            f"Voice set to cloud ({preset_id} / {model}). "
            "Other provider keys were kept. Stop listening, then start again (Win+V)."
        ),
        "path": str(_config_local()),
    }


def set_telegram(payload: dict[str, Any]) -> dict[str, Any]:
    from osagent.telegram_channel import set_telegram as _set

    return _set(payload)


def _deep_agent_snapshot() -> dict[str, Any]:
    try:
        from osagent.deep_agent import snapshot

        return snapshot()
    except Exception as exc:  # noqa: BLE001
        return {
            "enabled": False,
            "goose_installed": False,
            "error": str(exc),
            "hint": "Deep Agent unavailable.",
        }


def set_deep_agent(payload: dict[str, Any]) -> dict[str, Any]:
    from osagent.deep_agent import set_deep_agent as _set

    return _set(payload)


def _cloud_snapshot(*, reveal_secrets: bool = False) -> dict[str, Any]:
    try:
        from osagent.cloud_drive import oauth_snapshot

        return oauth_snapshot(reveal_secrets=reveal_secrets)
    except Exception as exc:  # noqa: BLE001
        return {
            "ready": False,
            "error": str(exc),
            "hint": "Cloud OAuth settings unavailable.",
        }


def set_cloud_oauth(payload: dict[str, Any]) -> dict[str, Any]:
    from osagent.cloud_drive import set_oauth_client

    return set_oauth_client(payload)


def set_default_app(category: str, app: str, *, apply: bool = True) -> dict[str, Any]:
    from osagent.defaults_apps import set_category

    ok, msg = set_category(category, app, apply=apply)
    return {"ok": ok, "message": msg}


def apply_default_apps() -> dict[str, Any]:
    from osagent.defaults_apps import apply_xdg_defaults, load_prefs

    lines = apply_xdg_defaults(load_prefs())
    return {"ok": True, "message": "\n".join(lines), "lines": lines}


def set_wallpaper(source: str | None = None, *, solid_only: bool = False) -> dict[str, Any]:
    """Set desktop background. source= path to image, or None for brand default / solid."""
    blue = "#1565C0"
    dest = _wallpaper_path()
    ice = Path.home() / ".icewm"
    ice.mkdir(parents=True, exist_ok=True)

    image_path: Path | None = None
    if solid_only:
        image_path = None
    elif source:
        src = Path(source).expanduser()
        if not src.is_file():
            return {"ok": False, "message": f"Image not found: {src}"}
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            image_path = dest
        except OSError as exc:
            return {"ok": False, "message": f"Could not copy wallpaper: {exc}"}
    else:
        stock = Path("/usr/share/picosoul/wallpaper.png")
        if stock.is_file():
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(stock, dest)
                image_path = dest
            except OSError:
                image_path = stock if stock.is_file() else None
        elif dest.is_file():
            image_path = dest

    if image_path and image_path.is_file():
        pref = (
            f'DesktopBackgroundImage="{image_path.as_posix()}"\n'
            f'DesktopBackgroundColor="{blue}"\n'
            "DesktopBackgroundScaled=1\n"
            "DesktopBackgroundCenter=1\n"
        )
        msg = f"Wallpaper set to {image_path}"
    else:
        pref = f'DesktopBackgroundImage=""\nDesktopBackgroundColor="{blue}"\n'
        msg = f"Desktop solid colour {blue}"

    try:
        (ice / "prefoverride").write_text(pref, encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "message": f"Could not write IceWM prefs: {exc}"}

    if os.name != "nt":
        try:
            if shutil.which("icewmbg"):
                if image_path and image_path.is_file():
                    subprocess.Popen(
                        ["icewmbg", "-p", "-i", str(image_path), "-k", blue, "-a", "1"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    subprocess.Popen(
                        ["icewmbg", "-p", "-k", blue],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            if shutil.which("xsetroot"):
                subprocess.Popen(
                    ["xsetroot", "-solid", blue],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except OSError:
            pass

    return {"ok": True, "message": msg, "wallpaper": str(image_path) if image_path else ""}


def open_settings_ui(*, port: int = SETTINGS_PORT, open_browser: bool = True) -> dict[str, Any]:
    """Start (or reuse) the local settings HTTP server and open the browser."""
    import time

    from osagent.settings.http_server import _open_browser, ensure_server

    url = ensure_server(port=port)
    # Avoid Brave "site can't be reached" before the listen socket is ready
    time.sleep(0.35)
    if open_browser:
        _open_browser(url)
    return {
        "ok": True,
        "message": f"Settings UI: {url} (keep the agent / settings window open)",
        "url": url,
    }


_server_lock = threading.Lock()
