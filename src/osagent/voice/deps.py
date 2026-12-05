"""Ensure vosk + sounddevice are importable (payload vendor or persistence install)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from osagent.paths import writable_state_dir

_VOICE_PKGS = ("vosk", "sounddevice")


def voice_vendor_dir() -> Path:
    d = writable_state_dir() / "vendor"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _prepend_sys_path(path: Path) -> None:
    s = str(path.resolve())
    if s not in sys.path:
        sys.path.insert(0, s)
    # Also help child imports see it
    cur = os.environ.get("PYTHONPATH", "")
    parts = [p for p in cur.split(os.pathsep) if p]
    if s not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([s, *parts]) if parts else s


def voice_libs_available() -> bool:
    try:
        import sounddevice  # noqa: F401
        import vosk  # noqa: F401

        return True
    except ImportError:
        return False


def _pip_install_voice(target: Path) -> tuple[bool, str]:
    target.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--target",
        str(target),
        *_VOICE_PKGS,
    ]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"pip failed to run: {exc}"
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "").strip()
        return False, err[-800:] or f"pip exit {completed.returncode}"
    return True, "ok"


def _ensure_portaudio() -> str | None:
    """Best-effort apt install of libportaudio2. Returns note or None."""
    if os.name == "nt":
        return None
    # Already present?
    for name in ("libportaudio.so.2", "libportaudio.so"):
        try:
            import ctypes.util

            if ctypes.util.find_library("portaudio"):
                return None
        except Exception:
            break
    apt = None
    for cand in ("apt-get", "apt"):
        from shutil import which

        if which(cand):
            apt = cand
            break
    if not apt:
        return "install PortAudio: sudo apt-get install -y libportaudio2"
    prefix: list[str] = []
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        from shutil import which

        if which("sudo"):
            prefix = ["sudo", "-n"]
        else:
            return "install PortAudio: sudo apt-get install -y libportaudio2"
    try:
        subprocess.run(
            [*prefix, apt, "install", "-y", "libportaudio2"],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "install PortAudio: sudo apt-get install -y libportaudio2"
    return None


def ensure_voice_libs(*, progress: Any = print) -> None:
    """
    Make vosk + sounddevice importable.

    Order: already on path → persistence vendor → pip --target state/vendor.
    Raises RuntimeError with fix steps if still missing.
    """
    # Prefer persistence vendor ahead of RO payload (may be empty/old)
    vend = voice_vendor_dir()
    _prepend_sys_path(vend)

    if voice_libs_available():
        note = _ensure_portaudio()
        if note and progress:
            progress(f"[voice] hint: {note}")
        return

    if progress:
        progress(
            "[voice] Installing vosk + sounddevice into "
            f"{vend} (one-time; needs network)…"
        )
    ok, detail = _pip_install_voice(vend)
    _prepend_sys_path(vend)
    if not ok or not voice_libs_available():
        raise RuntimeError(
            "Voice libraries missing (vosk / sounddevice).\n"
            "  Tried auto-install into persistence vendor and failed.\n"
            f"  Detail: {detail}\n"
            "  Manual fix (on PicoSoul):\n"
            "    sudo apt-get install -y libportaudio2 python3-pip\n"
            f"    python3 -m pip install --target {vend} vosk sounddevice\n"
            "  Then restart the agent and type: start audio\n"
            "  Or rebuild the payload (requirements-payload includes vosk/sounddevice)."
        )

    note = _ensure_portaudio()
    if note and progress:
        progress(f"[voice] hint: {note}")
    if progress:
        progress("[voice] Libraries ready.")
