"""
Reap stuck PicoSoul helper processes (settings / LLM setup / defaults / remove-apps)
and excess headless PicoSurf copies.

Desktop launchers used to start helpers with Terminal=false, leaving invisible
background copies. This daemon keeps at most one healthy instance per helper
and kills orphans that look dead (no window, repeated log errors).
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_STARTED = False
_LOCK = threading.Lock()


@dataclass(frozen=True)
class _WatchSpec:
    kind: str
    # Substrings that must all appear in /proc/<pid>/cmdline (null-separated → spaces)
    cmdline_all: tuple[str, ...]
    max_keep: int = 1
    # Never kill if this many or fewer
    # Prefer killing processes without a controlling TTY when over limit


_SPECS: tuple[_WatchSpec, ...] = (
    _WatchSpec(
        "settings",
        ("picosoul-agent", "--settings"),
        max_keep=1,
    ),
    _WatchSpec(
        "settings-module",
        ("osagent.settings",),
        max_keep=1,
    ),
    _WatchSpec(
        "setup-llm",
        ("picosoul-setup-llm",),
        max_keep=1,
    ),
    _WatchSpec(
        "setup-defaults",
        ("picosoul-setup-defaults",),
        max_keep=1,
    ),
    _WatchSpec(
        "remove-apps",
        ("picosoul-remove-apps",),
        max_keep=1,
    ),
    # Allow one interactive PicoSurf; reap extras that look headless/orphaned
    _WatchSpec(
        "picosurf",
        ("picosurf",),
        max_keep=2,
    ),
)


def _proc_dirs() -> list[Path]:
    root = Path("/proc")
    if not root.is_dir():
        return []
    out: list[Path] = []
    try:
        for p in root.iterdir():
            if p.name.isdigit():
                out.append(p)
    except OSError:
        return []
    return out


def _read_cmdline(proc: Path) -> str:
    try:
        raw = (proc / "cmdline").read_bytes()
    except OSError:
        return ""
    if not raw:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()


def _has_tty(proc: Path) -> bool:
    try:
        # fd/0 symlink → /dev/pts/N when interactive
        fd0 = (proc / "fd" / "0").resolve()
        return "pts" in str(fd0) or str(fd0).startswith("/dev/tty")
    except OSError:
        return False


def _parent_is_xterm(proc: Path) -> bool:
    try:
        stat = (proc / "stat").read_text(encoding="utf-8", errors="replace")
        # pid (comm) state ppid …
        rparen = stat.rfind(")")
        if rparen < 0:
            return False
        parts = stat[rparen + 2 :].split()
        if len(parts) < 2:
            return False
        ppid = parts[1]
        pcmd = _read_cmdline(Path("/proc") / ppid).lower()
        return "xterm" in pcmd or "xfce4-terminal" in pcmd or "lxterminal" in pcmd
    except OSError:
        return False


def _start_time(proc: Path) -> int:
    try:
        # use starttime from stat field 22 (after comm)
        stat = (proc / "stat").read_text(encoding="utf-8", errors="replace")
        rparen = stat.rfind(")")
        parts = stat[rparen + 2 :].split()
        return int(parts[19])  # starttime
    except (OSError, IndexError, ValueError):
        return 0


def _match_spec(cmdline: str, spec: _WatchSpec) -> bool:
    low = cmdline.lower()
    if not all(tok.lower() in low for tok in spec.cmdline_all):
        return False
    # Avoid matching the watchdog's own python -c snippets or editors
    if "helper_watchdog" in low:
        return False
    # PicoSurf binary only — not paths mentioning the word in unrelated cmds
    if spec.kind == "picosurf":
        # require argv0-ish picosurf, not only a URL/path mention
        if not re.search(r"(^|[/\s])picosurf(\s|$)", low):
            return False
    return True


def _log_failure_score() -> int:
    """Count recent failure markers in known helper logs."""
    score = 0
    roots = [
        Path("/var/lib/picosoul"),
        Path.home() / ".config" / "picosoul",
    ]
    names = (
        "llama-server.log",
        "settings.log",
        "picosoul-settings.log",
        "agent.log",
    )
    markers = (
        "traceback (most recent call last)",
        "address already in use",
        "error:",
        "failed to",
        "errno",
    )
    for root in roots:
        for name in names:
            path = root / name
            try:
                if not path.is_file() or path.stat().st_size < 8:
                    continue
                # Tail ~8 KiB
                data = path.read_bytes()[-8192:].decode("utf-8", errors="replace").lower()
            except OSError:
                continue
            for m in markers:
                if m in data:
                    score += data.count(m)
    return score


def _kill(pid: int, log: Callable[[str], None]) -> None:
    if pid <= 1 or pid == os.getpid():
        return
    try:
        os.kill(pid, 15)  # SIGTERM
        log(f"helper-watchdog: SIGTERM pid={pid}")
    except OSError:
        return
    time.sleep(0.4)
    try:
        os.kill(pid, 0)
    except OSError:
        return
    try:
        os.kill(pid, 9)
        log(f"helper-watchdog: SIGKILL pid={pid}")
    except OSError:
        pass


def reap_once(*, log: Callable[[str], None] | None = None) -> int:
    """Single scan. Returns number of processes signaled."""
    if os.name == "nt":
        return 0
    _log = log or (lambda _m: None)
    killed = 0
    fail_score = _log_failure_score()
    aggressive = fail_score >= 6

    for spec in _SPECS:
        matches: list[tuple[int, Path, bool, bool, int]] = []
        for proc in _proc_dirs():
            try:
                pid = int(proc.name)
            except ValueError:
                continue
            if pid == os.getpid():
                continue
            cmd = _read_cmdline(proc)
            if not cmd or not _match_spec(cmd, spec):
                continue
            tty = _has_tty(proc)
            xterm = _parent_is_xterm(proc)
            matches.append((pid, proc, tty, xterm, _start_time(proc)))

        if len(matches) <= spec.max_keep and not (
            aggressive and spec.kind.startswith("settings") and len(matches) > 1
        ):
            # Still drop clearly headless extras beyond 0 when aggressive? skip
            if len(matches) <= spec.max_keep:
                # Kill headless orphans only when we have a better (tty/xterm) copy
                headed = [m for m in matches if m[2] or m[3]]
                headless = [m for m in matches if not m[2] and not m[3]]
                if headed and headless:
                    for pid, *_rest in headless:
                        _kill(pid, _log)
                        killed += 1
                continue

        # Too many: prefer keeping newest with tty/xterm
        matches.sort(key=lambda t: ((1 if (t[2] or t[3]) else 0), t[4]), reverse=True)
        keep_n = spec.max_keep
        if aggressive and spec.kind.startswith("settings"):
            keep_n = 1
        keep = {m[0] for m in matches[:keep_n]}
        for pid, _proc, tty, xterm, _st in matches:
            if pid in keep:
                continue
            # Never kill the only headed picosurf if under max — already handled
            _kill(pid, _log)
            killed += 1

    return killed


def start_helper_watchdog(
    *,
    interval_sec: float = 40.0,
    on_log: Callable[[str], None] | None = None,
) -> bool:
    """Start background reaper once. Returns True if started (or already running)."""
    global _STARTED
    if os.name == "nt":
        return False
    with _LOCK:
        if _STARTED:
            return True
        _STARTED = True

    def _emit(msg: str) -> None:
        if on_log:
            try:
                on_log(msg)
            except Exception:
                pass

    def _loop() -> None:
        # First pass after a short delay (let desktop settle)
        time.sleep(12.0)
        while True:
            try:
                n = reap_once(log=_emit)
                if n and on_log is None:
                    print(f"  [helper-watchdog] reaped {n} stuck process(es)", flush=True)
            except Exception as exc:  # noqa: BLE001
                _emit(f"helper-watchdog error: {exc}")
            time.sleep(max(15.0, float(interval_sec)))

    threading.Thread(target=_loop, name="picosoul-helper-watchdog", daemon=True).start()
    return True
