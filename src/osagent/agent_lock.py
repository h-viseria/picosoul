"""Single running PicoSoul agent (bar UI or Advanced terminal)."""

from __future__ import annotations

import os
from pathlib import Path

from osagent.paths import writable_state_dir

_LOCK_NAME = "agent.lock"
_held: Path | None = None


def lock_path() -> Path:
    return writable_state_dir() / _LOCK_NAME


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def acquire_agent_lock() -> bool:
    """Return True if this process now owns the agent lock."""
    global _held
    path = lock_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return True
    if path.is_file():
        try:
            old = int((path.read_text(encoding="utf-8") or "0").strip() or "0")
        except (OSError, ValueError):
            old = 0
        if old and old != os.getpid() and _pid_alive(old):
            return False
    try:
        path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    except OSError:
        return True
    _held = path
    return True


def owns_agent_lock() -> bool:
    return _held is not None


def release_agent_lock() -> None:
    global _held
    path = _held or lock_path()
    _held = None
    try:
        if path.is_file():
            raw = (path.read_text(encoding="utf-8") or "").strip()
            if raw == str(os.getpid()):
                path.unlink(missing_ok=True)
    except OSError:
        pass
