"""On-device Moonshine speech-to-text."""

from __future__ import annotations

import os
import threading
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

_lock = threading.Lock()
_mic: Any = None
_loaded_model = ""
_load_error: BaseException | None = None
_loading = False
_ready = threading.Event()


def _prepare_cache() -> None:
    cache = writable_state_dir() / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("XDG_CACHE_HOME", str(cache))
    models = writable_state_dir() / "models" / "moonshine"
    models.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MOONSHINE_VOICE_CACHE", str(cache / "moonshine_voice"))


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


def moonshine_ready(model_name: str | None = None) -> bool:
    wanted = (model_name or _loaded_model or "small_streaming").strip().lower()
    return bool(_mic is not None and _ready.is_set() and _loaded_model == wanted)


def preload_moonshine(
    *,
    model_name: str,
    device: int | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> Any:
    """Download/load Moonshine into memory without opening the microphone."""
    global _mic, _loaded_model, _load_error, _loading

    wanted = (model_name or "small_streaming").strip().lower() or "small_streaming"
    with _lock:
        if _mic is not None and _loaded_model == wanted and _ready.is_set():
            return _mic
        if _loading:
            wait = True
        else:
            wait = False
            _loading = True
            _load_error = None
            _ready.clear()
    if wait:
        _ready.wait()
        if _load_error is not None:
            raise RuntimeError(f"Moonshine preload failed: {_load_error}") from _load_error
        if _mic is not None and _loaded_model == wanted:
            return _mic
        return preload_moonshine(
            model_name=wanted, device=device, on_progress=on_progress
        )

    try:
        _prepare_cache()
        from moonshine_voice import MicTranscriber  # type: ignore

        def _progress(fraction: float, filename: str) -> None:
            if on_progress:
                pct = int(max(0.0, min(1.0, float(fraction))) * 100)
                on_progress(f"[voice] downloading Moonshine {pct}% {filename}")

        if _mic is not None:
            close_moonshine()

        mic = MicTranscriber().language("en").model_arch(_model_arch(wanted))
        if device is not None:
            mic = mic.device(device)
        mic = mic.on_progress(_progress)
        if on_progress:
            on_progress(
                f"[voice] loading Moonshine ({wanted})"
                " — first run may download the model…"
            )
        mic.load()
        try:
            mic.set_keyterms(_KEYTERMS)
        except Exception:
            pass
        with _lock:
            _mic = mic
            _loaded_model = wanted
            _load_error = None
        if on_progress:
            on_progress(f"[voice] Moonshine ready ({wanted}). Win+V to listen.")
        return mic
    except Exception as exc:
        with _lock:
            _mic = None
            _loaded_model = ""
            _load_error = exc
        raise
    finally:
        with _lock:
            _loading = False
            _ready.set()


def start_moonshine_preload(
    *,
    model_name: str,
    device: int | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> threading.Thread:
    """Load Moonshine in the background during agent startup."""

    def _run() -> None:
        try:
            from osagent.voice.deps import ensure_voice_libs

            ensure_voice_libs(progress=on_progress or print)
            preload_moonshine(
                model_name=model_name,
                device=device,
                on_progress=on_progress,
            )
        except Exception as exc:  # noqa: BLE001
            if on_progress:
                on_progress(f"[voice] Moonshine preload failed: {exc}")

    thread = threading.Thread(
        target=_run,
        name="osagent-moonshine-preload",
        daemon=True,
    )
    thread.start()
    return thread


def close_moonshine() -> None:
    global _mic, _loaded_model
    mic = None
    with _lock:
        mic = _mic
        _mic = None
        _loaded_model = ""
        _ready.clear()
    if mic is None:
        return
    try:
        mic.stop()
    except Exception:
        pass
    try:
        mic.close()
    except Exception:
        pass


def run_moonshine(
    *,
    model_name: str,
    device: int | None,
    stop_flag: Callable[[], bool],
    on_line: Callable[[str], None],
    on_progress: Callable[[str], None] | None = None,
) -> Any:
    """Use the preloaded Moonshine model, start the mic, block until stop."""
    import time

    wanted = (model_name or "small_streaming").strip().lower() or "small_streaming"
    if _loading and not moonshine_ready(wanted):
        if on_progress:
            on_progress("[voice] waiting for Moonshine to finish loading…")
        _ready.wait()
    mic = preload_moonshine(
        model_name=wanted,
        device=device,
        on_progress=on_progress,
    )
    mic.on_line(lambda line: on_line(str(getattr(line, "text", line) or "")))
    if device is not None:
        try:
            mic.device(device)
        except Exception:
            pass
    if on_progress:
        on_progress(
            f"[voice] local Moonshine ({wanted}) — "
            "listening… (Win+V or say 'stop audio' to stop)"
        )
    mic.start()
    try:
        while not stop_flag():
            time.sleep(0.15)
    finally:
        try:
            mic.stop()
        except Exception:
            pass
    return mic
