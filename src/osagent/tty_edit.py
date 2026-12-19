"""Line editing for interactive prompts (backspace, arrows, history)."""

from __future__ import annotations

import atexit
from pathlib import Path

_HIST = Path("/tmp/picosoul-agent-history")
_ENABLED = False


def enable_line_editing() -> None:
    """
    Turn on GNU readline for input() when available.

    Session history lives in /tmp (gone on reboot). Safe no-op on Windows
    or if readline is missing.
    """
    global _ENABLED
    if _ENABLED:
        return
    try:
        import readline
    except ImportError:
        return

    try:
        readline.parse_and_bind("set editing-mode emacs")
        readline.parse_and_bind("set enable-keypad on")
        # Backspace / Delete
        readline.parse_and_bind('"\\C-?": backward-delete-char')
        readline.parse_and_bind('"\\C-h": backward-delete-char')
        readline.parse_and_bind('"\\e[3~": delete-char')
        # Arrows
        readline.parse_and_bind('"\\e[A": previous-history')
        readline.parse_and_bind('"\\e[B": next-history')
        readline.parse_and_bind('"\\e[C": forward-char')
        readline.parse_and_bind('"\\e[D": backward-char')
        readline.parse_and_bind('"\\e[H": beginning-of-line')
        readline.parse_and_bind('"\\e[F": end-of-line')
        readline.parse_and_bind('"\\e[1~": beginning-of-line')
        readline.parse_and_bind('"\\e[4~": end-of-line')
        readline.set_history_length(200)
        try:
            if _HIST.is_file():
                readline.read_history_file(str(_HIST))
        except OSError:
            pass

        def _save() -> None:
            try:
                readline.write_history_file(str(_HIST))
            except OSError:
                pass

        atexit.register(_save)
        _ENABLED = True
    except Exception:
        return
