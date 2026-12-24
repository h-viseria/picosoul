"""On-device Moonshine speech-to-text."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from osagent.paths import writable_state_dir

_KEYTERMS = [
    "PicoSoul",
    "Brave",
    "LibreOffice",
    "PicoSurf",
    "Settings",
    "Moonshine",
]


def _prepare_cache() -> None:
    cache = writable_state_dir() / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("XDG_CACHE_HOME", str(cache))
    models = writable_state_dir() / "models" / "moonshine"
    models.mkdir(parents=True, exist_ok=True)


def _model_arch(name: str) -> Any:
    wanted = (name or "small_streaming").strip().lower().replace("-", "_")
    aliases = {
        "tiny": "tiny_streaming",
        "small": "small_streaming",
        "medium": "medium_streaming",
    }
    wanted = aliases.get(wanted, wanted)
    try:
        from moonshine_voice import ModelArch  # type: ignore

        for attr in (
            wanted.upper(),
            wanted.upper().replace("STREAMING", "STREAMING"),
        ):
            if hasattr(ModelArch, attr):
                return getattr(ModelArch, attr)
        # Common enum spellings
        for attr in dir(ModelArch):
            if attr.lower() == wanted or attr.lower().replace("_", "") == wanted.replace(
                "_", ""
            ):
                return getattr(ModelArch, attr)
    except Exception:
        pass
    return wanted


def run_moonshine(
    *,
    model_name: str,
    device: int | None,
    stop_flag: Callable[[], bool],
    on_line: Callable[[str], None],
    on_progress: Callable[[str], None] | None = None,
) -> Any:
    """Load Moonshine, start the mic, and block until stop_flag() is true."""
    import time

    _prepare_cache()
    from moonshine_voice import MicTranscriber  # type: ignore

    def _progress(fraction: float, filename: str) -> None:
        if on_progress:
            pct = int(max(0.0, min(1.0, float(fraction))) * 100)
            on_progress(f"[voice] downloading Moonshine {pct}% {filename}")

    mic = MicTranscriber().language("en").model_arch(_model_arch(model_name))
    if device is not None:
        mic = mic.device(device)
    mic = mic.on_progress(_progress).on_line(lambda line: on_line(str(getattr(line, "text", line) or "")))
    if on_progress:
        on_progress("[voice] loading Moonshine (first run may download the model)…")
    mic.load()
    try:
        mic.set_keyterms(_KEYTERMS)
    except Exception:
        pass
    mic.start()
    try:
        while not stop_flag():
            time.sleep(0.15)
    finally:
        try:
            mic.stop()
        except Exception:
            pass
        try:
            mic.close()
        except Exception:
            pass
    return mic
