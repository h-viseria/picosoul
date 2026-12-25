"""Minimal PicoSoul search-bar UI (Tkinter).

One line: type, speak, or Telegram. Replies appear in a pane under the bar.
"""

from __future__ import annotations

import builtins
import queue
import sys
import threading
from collections.abc import Callable
from typing import Any

PLACEHOLDER = "Listening.."
WORKING = "Working.."
_BAR_BG = "#FFFFFF"
_BAR_FG = "#202124"
_PLACEHOLDER_FG = "#9AA0A6"
_BORDER = "#DFE1E5"
_PANE_BG = "#F1F3F4"
_PANE_FG = "#202124"
_WIDTH = 640
_BAR_H = 52
_HIDE_MS = 22000


class _AskGate:
    """Block a worker until the bar submits an answer."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._answer = ""
        self.waiting = False

    def ask(self, prompt: str) -> str:
        self._answer = ""
        self.waiting = True
        self._event.clear()
        self._event.wait()
        self.waiting = False
        return self._answer

    def submit(self, text: str) -> None:
        self._answer = text
        self._event.set()


class SearchBar:
    """Google-style one-line prompt with a reply pane underneath."""

    def __init__(
        self,
        *,
        handle_line: Callable[[str, str], str | None],
        voice_running: Callable[[], bool] | None = None,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        import tkinter as tk
        from tkinter import font as tkfont

        self._tk = tk
        self._handle_line = handle_line
        self._voice_running = voice_running
        self._on_close = on_close
        self._incoming: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._ask = _AskGate()
        self._busy = False
        self._placeholder_on = True
        self._hide_job: str | None = None
        self._placed = False
        self._drag = {"x": 0, "y": 0}
        self._orig_input = builtins.input
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        self._closed = False

        root = tk.Tk()
        self.root = root
        root.title("PicoSoul")
        # Normal window: IceWM can raise/lower it, and it can sit behind Brave.
        try:
            root.wm_attributes("-topmost", False)
        except tk.TclError:
            pass
        try:
            root.wm_attributes("-alpha", 0.96)
        except tk.TclError:
            pass
        root.configure(bg=_BORDER)
        root.resizable(False, False)
        root.minsize(_WIDTH, _BAR_H + 2)

        ui_font = tkfont.Font(family="DejaVu Sans", size=14)
        pane_font = tkfont.Font(family="DejaVu Sans", size=11)

        shell = tk.Frame(root, bg=_BORDER, bd=0, highlightthickness=0)
        shell.pack(fill="both", expand=True, padx=1, pady=1)

        bar = tk.Frame(shell, bg=_BAR_BG, height=_BAR_H)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self._bar = bar

        entry = tk.Entry(
            bar,
            font=ui_font,
            bg=_BAR_BG,
            fg=_PLACEHOLDER_FG,
            insertbackground=_BAR_FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
        )
        entry.pack(fill="both", expand=True, padx=22, pady=10)
        entry.insert(0, PLACEHOLDER)
        self._entry = entry

        pane = tk.Text(
            shell,
            font=pane_font,
            bg=_PANE_BG,
            fg=_PANE_FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            wrap="word",
            height=1,
            padx=16,
            pady=10,
            state="disabled",
            cursor="arrow",
        )
        self._pane = pane

        entry.bind("<Key>", self._on_key)
        entry.bind("<FocusOut>", self._on_focus_out)
        entry.bind("<Return>", self._submit)
        entry.bind("<Escape>", self._quit)
        entry.bind("<ButtonPress-1>", lambda _e: self._clear_placeholder())
        root.bind("<Escape>", self._quit)
        bar.bind("<ButtonPress-1>", self._start_drag)
        bar.bind("<B1-Motion>", self._on_drag)

        self._place(_BAR_H + 2)
        root.after(80, lambda: entry.focus_force())

    def post(self, text: str, source: str) -> None:
        """Show an utterance from voice/Telegram and run it."""
        text = (text or "").strip()
        if not text:
            return
        self._ui(lambda: self._begin_external(text, source))

    def display_utterance(self, text: str) -> None:
        shown = (text or "").strip()
        if shown:
            self._ui(lambda: self._show_line(shown))

    def display_reply(self, text: str) -> None:
        self._ui(lambda: self._replace_reply(text or ""))

    def show_status(self, text: str) -> None:
        self._ui(lambda: self._show_reply(text))

    def run(self) -> int:
        builtins.input = self._gui_input  # type: ignore[assignment]
        sys.stdout = _PaneStream(self)  # type: ignore[assignment]
        sys.stderr = _PaneStream(self)  # type: ignore[assignment]
        worker = threading.Thread(
            target=self._worker,
            name="picosoul-gui-agent",
            daemon=True,
        )
        worker.start()
        try:
            self.root.mainloop()
        finally:
            self._shutdown()
        return 0

    def _ui(self, fn: Callable[[], None]) -> None:
        if self._closed:
            return
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def _place(self, height: int) -> None:
        self.root.update_idletasks()
        if not self._placed:
            sw = self.root.winfo_screenwidth()
            x = max(16, (sw - _WIDTH) // 2)
            self.root.geometry(f"{_WIDTH}x{height}+{x}+56")
            self._placed = True
            return
        # Keep the user's dragged position; only change height for the reply pane.
        self.root.geometry(f"{_WIDTH}x{height}")

    def _set_placeholder(self) -> None:
        self._placeholder_on = True
        self._entry.configure(state="normal", fg=_PLACEHOLDER_FG)
        self._entry.delete(0, "end")
        self._entry.insert(0, PLACEHOLDER)

    def _clear_placeholder(self) -> None:
        if self._placeholder_on:
            self._placeholder_on = False
            self._entry.delete(0, "end")
            self._entry.configure(fg=_BAR_FG)

    def _entry_text(self) -> str:
        if self._placeholder_on:
            return ""
        return self._entry.get().strip()

    def _show_line(self, text: str, *, muted: bool = False) -> None:
        self._placeholder_on = muted and text == PLACEHOLDER
        self._entry.configure(
            state="normal",
            fg=_PLACEHOLDER_FG if muted else _BAR_FG,
        )
        self._entry.delete(0, "end")
        self._entry.insert(0, text)

    def _cancel_hide(self) -> None:
        if self._hide_job is not None:
            try:
                self.root.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None

    def _hide_pane(self) -> None:
        self._hide_job = None
        if self._pane.winfo_ismapped():
            self._pane.pack_forget()
            self._place(_BAR_H + 2)

    def _schedule_hide(self) -> None:
        self._cancel_hide()
        self._hide_job = self.root.after(_HIDE_MS, self._hide_pane)

    def _show_reply(self, text: str) -> None:
        body = (text or "").strip()
        if not body:
            return
        self._pane.configure(state="normal")
        current = self._pane.get("1.0", "end").strip()
        if current:
            self._pane.insert("end", "\n" + body)
        else:
            self._pane.delete("1.0", "end")
            self._pane.insert("1.0", body)
        shown = self._pane.get("1.0", "end").strip()
        self._pane.configure(state="disabled")
        lines = min(12, max(2, shown.count("\n") + 1 + len(shown) // 72))
        self._pane.configure(height=lines)
        if not self._pane.winfo_ismapped():
            self._pane.pack(fill="both", expand=True)
        self.root.update_idletasks()
        extra = self._pane.winfo_reqheight()
        self._place(_BAR_H + extra + 4)
        self._schedule_hide()

    def _replace_reply(self, text: str) -> None:
        self._pane.configure(state="normal")
        self._pane.delete("1.0", "end")
        self._pane.configure(state="disabled")
        self._show_reply(text)

    def _idle_prompt(self, *, grab_focus: bool = False) -> None:
        self._busy = False
        self._entry.configure(state="normal")
        if self._voice_running and self._voice_running():
            self._show_line(PLACEHOLDER, muted=True)
        else:
            self._set_placeholder()
        if grab_focus:
            try:
                self._entry.focus_set()
            except self._tk.TclError:
                pass

    def _yield_to_other_windows(self) -> None:
        """Drop behind the app that was just opened so typing goes there."""
        try:
            self.root.lower()
        except self._tk.TclError:
            pass

    def _gui_input(self, prompt: str = "") -> str:
        shown = (prompt or "").strip() or "Confirm?"
        self._ui(lambda p=shown: self._begin_ask(p))
        return self._ask.ask(shown)

    def _begin_ask(self, prompt: str) -> None:
        self._busy = True
        self._replace_reply(prompt)
        self._placeholder_on = False
        self._entry.configure(state="normal", fg=_BAR_FG)
        self._entry.delete(0, "end")
        try:
            self.root.lift()
        except self._tk.TclError:
            pass
        self._entry.focus_set()

    def _begin_external(self, text: str, source: str) -> None:
        if self._busy or self._ask.waiting:
            self._incoming.put((text, source))
            return
        self._busy = True
        self._show_line(text)
        self._replace_reply("")
        self._show_line(WORKING, muted=True)
        self._incoming.put((text, source))

    def _submit(self, _event: object | None = None) -> str:
        if self._ask.waiting:
            self._ask.submit(self._entry.get().strip())
            self._show_line(WORKING, muted=True)
            return "break"
        if self._busy:
            return "break"
        text = self._entry_text()
        if not text:
            return "break"
        if text.lower() in {"quit", "exit", "/bye", ":q"}:
            self._quit()
            return "break"
        self._busy = True
        self._show_line(text)
        self._replace_reply("")
        self._show_line(WORKING, muted=True)
        self._incoming.put((text, "text"))
        return "break"

    def _on_key(self, event: Any) -> str | None:
        if self._placeholder_on and event.keysym not in {
            "Return",
            "Escape",
            "Tab",
            "Shift_L",
            "Shift_R",
            "Control_L",
            "Control_R",
            "Alt_L",
            "Alt_R",
            "Win_L",
            "Win_R",
            "Super_L",
            "Super_R",
        }:
            self._clear_placeholder()
        return None

    def _on_focus_out(self, _event: object | None = None) -> None:
        # Do not steal focus back — that made typing jump between Brave and the bar.
        if not self._busy and not self._ask.waiting and not self._entry_text():
            self._idle_prompt(grab_focus=False)

    def _start_drag(self, event: Any) -> None:
        self._drag["x"] = event.x_root - self.root.winfo_x()
        self._drag["y"] = event.y_root - self.root.winfo_y()

    def _on_drag(self, event: Any) -> None:
        self.root.geometry(
            f"+{event.x_root - self._drag['x']}+{event.y_root - self._drag['y']}"
        )

    def _quit(self, _event: object | None = None) -> None:
        if self._ask.waiting:
            self._ask.submit("n")
        try:
            self.root.destroy()
        except Exception:
            pass

    def _worker(self) -> None:
        while True:
            item = self._incoming.get()
            if item is None:
                break
            text, source = item
            try:
                reply = self._handle_line(text, source)
            except Exception as exc:  # noqa: BLE001
                reply = f"Error: {exc}"

            def _done(r: str | None = reply, shown: str = text) -> None:
                if shown:
                    self._show_line(shown)
                if r:
                    self._replace_reply(r)
                self._idle_prompt(grab_focus=False)
                self._yield_to_other_windows()

            self._ui(_done)

    def _shutdown(self) -> None:
        self._closed = True
        builtins.input = self._orig_input
        sys.stdout = self._orig_stdout
        sys.stderr = self._orig_stderr
        self._incoming.put(None)
        if self._on_close:
            try:
                self._on_close()
            except Exception:
                pass


class _PaneStream:
    """Send leftover prints (confirm banners, errors) into the reply pane."""

    def __init__(self, bar: SearchBar) -> None:
        self._bar = bar
        self._buf = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.strip()
            if line:
                self._bar.show_status(line)
        return len(s)

    def flush(self) -> None:
        line = self._buf.strip()
        self._buf = ""
        if line:
            self._bar.show_status(line)

    def isatty(self) -> bool:
        return False


def run_gui_bar(
    *,
    handle_line: Callable[[str, str], str | None],
    voice_running: Callable[[], bool] | None = None,
    on_close: Callable[[], None] | None = None,
    bar_holder: list[SearchBar] | None = None,
) -> int:
    try:
        bar = SearchBar(
            handle_line=handle_line,
            voice_running=voice_running,
            on_close=on_close,
        )
    except ImportError as exc:
        sys.stderr.write(f"PicoSoul GUI needs Tkinter ({exc}).\n")
        return 1
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"PicoSoul GUI failed to start ({exc}).\n")
        return 1
    if bar_holder is not None:
        bar_holder.append(bar)
    return bar.run()
