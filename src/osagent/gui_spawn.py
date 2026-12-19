"""Launch GUI apps detached from the agent TTY so Chromium logs stay quiet."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Sequence


def popen_gui(
    cmd: Sequence[str],
    *,
    cwd: str | None = None,
) -> subprocess.Popen[bytes]:
    """Start a GUI program without attaching its stdout/stderr to this terminal."""
    argv = [str(x) for x in cmd if str(x)]
    if not argv:
        raise OSError("empty command")
    # Prefer the ISO quiet wrapper when present (desktop + agent share it)
    if os.name != "nt":
        quiet = shutil.which("picosoul-quiet")
        base = os.path.basename(argv[0])
        # xterm must keep a real PTY for Settings / helper TUIs
        if quiet and base not in {"picosoul-quiet", "picosoul-xterm", "xterm"}:
            argv = [quiet, *argv]
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if cwd:
        kwargs["cwd"] = cwd
    if os.name != "nt":
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)  # noqa: S603
