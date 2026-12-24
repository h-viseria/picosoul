"""Microphone capture with a simple energy VAD for cloud STT."""

from __future__ import annotations

import array
import math
import queue
from collections.abc import Callable
from typing import Any


def rms_int16(pcm: bytes) -> float:
    samples = array.array("h")
    samples.frombytes(pcm)
    if not samples:
        return 0.0
    acc = 0.0
    for value in samples:
        acc += float(value) * float(value)
    return math.sqrt(acc / len(samples))


def listen_utterances(
    *,
    sample_rate: int,
    device: int | None,
    stop_flag: Callable[[], bool],
    on_wav_pcm: Callable[[bytes], None],
    blocksize: int = 1600,
    start_rms: float = 450.0,
    silence_sec: float = 0.75,
    max_sec: float = 12.0,
    min_sec: float = 0.28,
) -> None:
    """Capture speech turns and hand raw PCM16 mono to on_wav_pcm."""
    import sounddevice as sd  # type: ignore

    audio_q: queue.Queue[bytes | None] = queue.Queue()

    def _callback(indata: Any, frames: int, _time: Any, status: Any) -> None:
        audio_q.put(bytes(indata))

    kwargs: dict[str, Any] = {
        "samplerate": sample_rate,
        "blocksize": blocksize,
        "dtype": "int16",
        "channels": 1,
        "callback": _callback,
    }
    if device is not None:
        kwargs["device"] = device

    speaking = False
    voiced = bytearray()
    silence_blocks = 0
    silence_limit = max(1, int(silence_sec * sample_rate / blocksize))
    max_blocks = max(1, int(max_sec * sample_rate / blocksize))
    min_bytes = int(min_sec * sample_rate * 2)

    with sd.RawInputStream(**kwargs):
        while not stop_flag():
            try:
                data = audio_q.get(timeout=0.25)
            except queue.Empty:
                continue
            if not data:
                continue
            level = rms_int16(data)
            if not speaking:
                if level >= start_rms:
                    speaking = True
                    voiced = bytearray(data)
                    silence_blocks = 0
                continue
            voiced.extend(data)
            if level < start_rms:
                silence_blocks += 1
            else:
                silence_blocks = 0
            too_long = (len(voiced) // (blocksize * 2)) >= max_blocks
            if silence_blocks >= silence_limit or too_long:
                pcm = bytes(voiced)
                speaking = False
                voiced = bytearray()
                silence_blocks = 0
                if len(pcm) >= min_bytes:
                    on_wav_pcm(pcm)
