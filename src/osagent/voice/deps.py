"""Ensure vosk + sounddevice are importable (payload vendor or persistence install)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from osagent.paths import project_root, writable_state_dir

_VOICE_PKGS = ("moonshine-voice", "sounddevice", "vosk")


def voice_vendor_dir() -> Path:
    d = writable_state_dir() / "vendor"
    d.mkdir(parents=True, exist_ok=True)
    return d


def payload_vendor_dirs() -> list[Path]:
    """Read-only (or staged) vendor trees that may already contain vosk/sounddevice."""
    roots: list[Path] = []
    env = os.environ.get("PICOSOUL_VENDOR", "").strip()
    if env:
        roots.append(Path(env))
    # Live payload mount layouts
    for p in (
        Path("/run/picosoul/payload/opt/picosoul/vendor"),
        Path("/run/picosoul/payload/vendor"),
        Path("/opt/picosoul/vendor"),
    ):
        roots.append(p)
    # Dev / staged payload next to sources
    try:
        roots.append(project_root() / "vendor")
    except Exception:
        pass
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            key = str(r.resolve()) if r.exists() else str(r)
        except OSError:
            key = str(r)
        if key in seen:
            continue
        seen.add(key)
        if r.is_dir():
            out.append(r)
    return out


def _prepend_sys_path(path: Path) -> None:
    try:
        s = str(path.resolve())
    except OSError:
        s = str(path)
    if s not in sys.path:
        sys.path.insert(0, s)
    cur = os.environ.get("PYTHONPATH", "")
    parts = [p for p in cur.split(os.pathsep) if p]
    if s not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([s, *parts]) if parts else s


def _apt_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        from shutil import which

        if which("sudo"):
            return ["sudo", "-n"]
    return []


def _apt_install(packages: list[str]) -> tuple[bool, str]:
    from shutil import which

    apt = which("apt-get") or which("apt")
    if not apt:
        return False, "apt not available"
    try:
        completed = subprocess.run(
            [*_apt_prefix(), apt, "install", "-y", "--no-install-recommends", *packages],
            capture_output=True,
            text=True,
            timeout=600,
            env={
                **os.environ,
                "DEBIAN_FRONTEND": "noninteractive",
                "APT_LISTCHANGES_FRONTEND": "none",
            },
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "").strip()
        return False, err[-600:] or f"apt exit {completed.returncode}"
    return True, "ok"


def voice_libs_available() -> bool:
    try:
        import sounddevice  # noqa: F401
    except ImportError:
        return False
    try:
        import moonshine_voice  # noqa: F401

        return True
    except ImportError:
        pass
    try:
        import vosk  # noqa: F401

        return True
    except ImportError:
        return False


def _ensure_pip(*, progress: Any = None) -> tuple[bool, str]:
    """Make `python -m pip` work (apt python3-pip / ensurepip)."""
    # Already usable?
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if completed.returncode == 0:
            return True, (completed.stdout or "").strip() or "pip ok"
    except (OSError, subprocess.TimeoutExpired):
        pass

    if progress:
        progress("[voice] pip missing — installing python3-pip…")
    ok, detail = _apt_install(["python3-pip"])
    if ok:
        try:
            completed = subprocess.run(
                [sys.executable, "-m", "pip", "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if completed.returncode == 0:
                return True, "python3-pip installed"
        except (OSError, subprocess.TimeoutExpired):
            pass

    # ensurepip (stdlib) as last resort
    try:
        if progress:
            progress("[voice] trying python -m ensurepip…")
        completed = subprocess.run(
            [sys.executable, "-m", "ensurepip", "--upgrade"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if completed.returncode == 0:
            return True, "ensurepip ok"
        detail2 = (completed.stderr or completed.stdout or detail)[-400:]
        return False, detail2 or detail or "pip unavailable"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{detail}; ensurepip: {exc}"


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
        # Common Bookworm wording
        if "No module named pip" in err or "No module named 'pip'" in err:
            return False, "No module named pip (install python3-pip)"
        return False, err[-800:] or f"pip exit {completed.returncode}"
    return True, "ok"


def _ensure_portaudio(*, progress: Any = None) -> str | None:
    """Best-effort apt install of libportaudio2. Returns note or None."""
    if os.name == "nt":
        return None
    try:
        import ctypes.util

        if ctypes.util.find_library("portaudio"):
            return None
    except Exception:
        pass
    if progress:
        progress("[voice] installing libportaudio2…")
    ok, detail = _apt_install(["libportaudio2"])
    if ok:
        return None
    return f"install PortAudio: sudo apt-get install -y libportaudio2 ({detail[:120]})"


def ensure_voice_libs(*, progress: Any = print) -> None:
    """
    Make Moonshine (or Vosk fallback) + sounddevice importable.

    Order:
      1) payload vendor (baked into squashfs)
      2) persistence vendor (/var/lib/picosoul/vendor)
      3) apt python3-pip + pip --target persistence vendor
    """
    # 1) Payload vendor first (should already contain vosk on current builds)
    for vend_ro in payload_vendor_dirs():
        _prepend_sys_path(vend_ro)

    # 2) Writable persistence vendor (may override / extend)
    vend = voice_vendor_dir()
    _prepend_sys_path(vend)

    if voice_libs_available():
        note = _ensure_portaudio(progress=progress)
        if note and progress:
            progress(f"[voice] hint: {note}")
        return

    if progress:
        progress(
            "[voice] moonshine-voice/sounddevice not in payload vendor — "
            f"installing into {vend} (needs network)…"
        )

    pip_ok, pip_detail = _ensure_pip(progress=progress)
    if not pip_ok:
        raise RuntimeError(
            "Voice libraries missing and pip is not available.\n"
            f"  Detail: {pip_detail}\n"
            "  Fix on PicoSoul:\n"
            "    sudo apt-get install -y libportaudio2 python3-pip\n"
            "    picosoul-fix-voice\n"
            "  Or rebuild/update the payload (requirements-payload includes moonshine-voice).\n"
            "  Then: start audio"
        )

    ok, detail = _pip_install_voice(vend)
    _prepend_sys_path(vend)
    if not ok or not voice_libs_available():
        raise RuntimeError(
            "Voice libraries missing (moonshine-voice / sounddevice).\n"
            "  Tried auto-install into persistence vendor and failed.\n"
            f"  Detail: {detail}\n"
            "  Manual fix:\n"
            "    sudo apt-get install -y libportaudio2 python3-pip\n"
            "    picosoul-fix-voice\n"
            f"    # or: python3 -m pip install --target {vend} moonshine-voice sounddevice\n"
            "  Then restart the agent and type: start audio"
        )

    note = _ensure_portaudio(progress=progress)
    if note and progress:
        progress(f"[voice] hint: {note}")
    if progress:
        progress("[voice] Libraries ready.")
