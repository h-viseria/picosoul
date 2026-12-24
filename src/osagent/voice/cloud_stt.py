"""Cloud speech-to-text: OpenAI-compatible transcriptions + Gemini Transcribe."""

from __future__ import annotations

import base64
from typing import Any

from osagent.config import VoiceConfig


def transcribe_wav(wav_bytes: bytes, cfg: VoiceConfig) -> str:
    protocol = (cfg.cloud.protocol or "openai").strip().lower()
    preset = (cfg.cloud.preset or "").strip().lower()
    if protocol == "gemini" or preset == "gemini":
        return _gemini_transcribe(wav_bytes, cfg)
    return _openai_transcribe(wav_bytes, cfg)


def _openai_transcribe(wav_bytes: bytes, cfg: VoiceConfig) -> str:
    import httpx

    key = cfg.resolve_cloud_key()
    if not key:
        raise RuntimeError(
            "Cloud voice needs an API key. Open Settings → Voice and paste a key."
        )
    base = (cfg.cloud.base_url or "").rstrip("/")
    if not base:
        raise RuntimeError("Cloud voice base URL is empty.")
    url = base + "/audio/transcriptions"
    headers = {"Authorization": f"Bearer {key}"}
    if "openrouter.ai" in base:
        headers["HTTP-Referer"] = "https://picosoul.local"
        headers["X-Title"] = "PicoSoul"
    data = {
        "model": cfg.cloud.model or "whisper-1",
        "language": cfg.cloud.language or "en",
        "response_format": "json",
        "prompt": (
            "PicoSoul desktop commands: open Brave, LibreOffice, Settings, "
            "PicoSurf, Files, Terminal, start audio, stop audio."
        ),
    }
    files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
    with httpx.Client(timeout=60.0) as client:
        resp = client.post(url, headers=headers, data=data, files=files)
    if resp.status_code >= 400:
        raise RuntimeError(_http_error("Cloud STT", resp))
    payload = _json(resp)
    text = str(payload.get("text") or "").strip()
    if not text and isinstance(payload.get("results"), dict):
        # Some gateways wrap the transcript
        text = str(payload["results"])
    return text


def _gemini_transcribe(wav_bytes: bytes, cfg: VoiceConfig) -> str:
    import httpx

    key = cfg.resolve_cloud_key("gemini")
    if not key:
        raise RuntimeError(
            "Gemini voice needs an API key. Open Settings → Voice and paste a Gemini key."
        )
    base = (cfg.cloud.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip(
        "/"
    )
    model = cfg.cloud.model or "gemini-transcribe-1"
    lang = (cfg.cloud.language or "en").strip() or "en"
    lang_code = "en-US" if lang.lower() in {"en", "en-us"} else lang
    body: dict[str, Any] = {
        "model": model,
        "input": [
            {
                "type": "audio",
                "mime_type": "audio/wav",
                "data": base64.b64encode(wav_bytes).decode("ascii"),
            }
        ],
        "generation_config": {
            "transcription_config": {
                "language_codes": [lang_code],
                "mode": {"type": "verbatim"},
                "custom_vocabulary": [
                    "PicoSoul",
                    "Brave",
                    "LibreOffice",
                    "PicoSurf",
                    "Moonshine",
                ],
            }
        },
    }
    url = f"{base}/interactions"
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    with httpx.Client(timeout=60.0) as client:
        resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            # Older keys / models: fall back to generateContent verbatim prompt
            fallback = _gemini_generate_content(
                client, base, key, wav_bytes, lang_code, model=model
            )
            if fallback:
                return fallback
            raise RuntimeError(_http_error("Gemini STT", resp))
    return _gemini_text(_json(resp))


def _gemini_generate_content(
    client: Any,
    base: str,
    key: str,
    wav_bytes: bytes,
    lang_code: str,
    *,
    model: str = "gemini-transcribe-1",
) -> str:
    url = f"{base}/models/{model or 'gemini-transcribe-1'}:generateContent"
    body = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            f"Transcribe this audio verbatim in {lang_code}. "
                            "Return only the spoken words, no commentary."
                        )
                    },
                    {
                        "inline_data": {
                            "mime_type": "audio/wav",
                            "data": base64.b64encode(wav_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ]
    }
    resp = client.post(
        url,
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json=body,
    )
    if resp.status_code >= 400:
        return ""
    data = _json(resp)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        return " ".join(str(p.get("text") or "") for p in parts).strip()
    except Exception:
        return ""


def _gemini_text(payload: dict[str, Any]) -> str:
    text = str(payload.get("output_text") or "").strip()
    if text:
        return text
    steps = payload.get("steps") or payload.get("outputs") or []
    chunks: list[str] = []
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            content = step.get("content") or step.get("output") or []
            if isinstance(content, str):
                chunks.append(content)
                continue
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("text"):
                        chunks.append(str(part["text"]))
                    elif isinstance(part, str):
                        chunks.append(part)
    return " ".join(c.strip() for c in chunks if c and str(c).strip()).strip()


def _json(resp: Any) -> dict[str, Any]:
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Cloud STT returned non-JSON: {resp.text[:240]}") from exc
    return data if isinstance(data, dict) else {"text": str(data)}


def _http_error(label: str, resp: Any) -> str:
    detail = (resp.text or "").strip().replace("\n", " ")
    return f"{label} HTTP {resp.status_code}: {detail[:280]}"
