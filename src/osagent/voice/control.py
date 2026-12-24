"""Local start/stop control for the running agent voice session (Win+V)."""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

from osagent.paths import writable_state_dir

_HANDLER: Callable[[str], str] | None = None
_SERVER: VoiceControlServer | None = None
_LOCK = threading.Lock()


_TCP_HOST = "127.0.0.1"
_TCP_PORT = 8766


def control_socket_path() -> Path:
    return writable_state_dir() / "voice.sock"


def control_endpoint_path() -> Path:
    return writable_state_dir() / "voice.endpoint"


def _unix_supported() -> bool:
    return hasattr(socket, "AF_UNIX") and os.name != "nt"


class VoiceControlServer:
    """Local listener so IceWM Win+V can toggle the agent mic."""

    def __init__(self, handler: Callable[[str], str]) -> None:
        self._handler = handler
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self.path = control_socket_path()
        self.endpoint = control_endpoint_path()
        self._unix = _unix_supported()

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._unlink_stale()
        if self._unix:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(str(self.path))
            try:
                os.chmod(self.path, 0o666)
            except OSError:
                pass
            endpoint = f"unix:{self.path}"
        else:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((_TCP_HOST, _TCP_PORT))
            endpoint = f"tcp:{_TCP_HOST}:{_TCP_PORT}"
        sock.listen(4)
        sock.settimeout(0.4)
        self._sock = sock
        self.endpoint.write_text(endpoint + "\n", encoding="utf-8")
        self._thread = threading.Thread(
            target=self._serve,
            name="osagent-voice-control",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        self._thread = None
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self._unlink_stale()

    def _unlink_stale(self) -> None:
        for path in (self.path, self.endpoint):
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass

    def _serve(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                continue
            try:
                self._handle_conn(conn)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle_conn(self, conn: socket.socket) -> None:
        conn.settimeout(8.0)
        try:
            raw = conn.recv(256)
        except OSError:
            return
        cmd = raw.decode("utf-8", errors="replace").strip().lower() or "toggle"
        if cmd not in {"toggle", "start", "stop", "status"}:
            reply = "err unknown command"
        else:
            try:
                reply = self._handler(cmd)
            except Exception as exc:  # noqa: BLE001
                reply = f"err {exc}"
        try:
            conn.sendall((reply.strip() + "\n").encode("utf-8"))
        except OSError:
            pass


def start_control_server(handler: Callable[[str], str]) -> VoiceControlServer:
    global _HANDLER, _SERVER
    with _LOCK:
        stop_control_server()
        server = VoiceControlServer(handler)
        server.start()
        _HANDLER = handler
        _SERVER = server
        return server


def stop_control_server() -> None:
    global _HANDLER, _SERVER
    server = _SERVER
    _SERVER = None
    _HANDLER = None
    if server is not None:
        server.stop()


def _connect_endpoint(endpoint: str) -> socket.socket:
    kind, _, rest = endpoint.partition(":")
    if kind == "unix":
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(8.0)
        sock.connect(rest)
        return sock
    if kind == "tcp":
        host, _, port_s = rest.rpartition(":")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(8.0)
        sock.connect((host or _TCP_HOST, int(port_s or _TCP_PORT)))
        return sock
    raise OSError(f"bad voice endpoint: {endpoint}")


def _default_endpoint() -> str:
    path = control_socket_path()
    if _unix_supported():
        return f"unix:{path}"
    return f"tcp:{_TCP_HOST}:{_TCP_PORT}"


def request_voice_command(command: str = "toggle", *, wait_sec: float = 10.0) -> str:
    """Ask the running agent to start/stop/toggle listening."""
    endpoint_file = control_endpoint_path()
    deadline = time.time() + max(0.5, wait_sec)
    last_err = "PicoSoul agent is not running"
    payload = (command or "toggle").strip().encode("utf-8") + b"\n"
    while time.time() < deadline:
        endpoint = ""
        try:
            if endpoint_file.is_file():
                endpoint = endpoint_file.read_text(encoding="utf-8").strip()
        except OSError:
            endpoint = ""
        if not endpoint:
            if _unix_supported() and control_socket_path().exists():
                endpoint = _default_endpoint()
            else:
                time.sleep(0.25)
                continue
        sock: socket.socket | None = None
        try:
            sock = _connect_endpoint(endpoint)
            sock.sendall(payload)
            chunks: list[bytes] = []
            while True:
                piece = sock.recv(256)
                if not piece:
                    break
                chunks.append(piece)
                if b"\n" in piece:
                    break
            reply = b"".join(chunks).decode("utf-8", errors="replace").strip()
            return reply or "err empty reply"
        except OSError as exc:
            last_err = str(exc)
            time.sleep(0.25)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    return f"err {last_err}"


def request_toggle(*, wait_sec: float = 10.0) -> int:
    reply = request_voice_command("toggle", wait_sec=wait_sec)
    if reply.startswith("ok"):
        print(reply[2:].strip() or "ok")
        return 0
    print(reply, flush=True)
    return 1


def ensure_desktop_hotkey() -> None:
    """Make Win+V available even if the current ISO keys file is older."""
    if os.name == "nt":
        return
    ice = Path.home() / ".icewm"
    if not ice.is_dir():
        return
    helper = writable_state_dir() / "bin" / "picosoul-voice-toggle"
    try:
        helper.parent.mkdir(parents=True, exist_ok=True)
        helper.write_text(_TOGGLE_SCRIPT, encoding="utf-8")
        helper.chmod(0o755)
    except OSError:
        helper = Path("/usr/local/bin/picosoul-voice-toggle")
    keys = ice / "keys"
    try:
        existing = keys.read_text(encoding="utf-8") if keys.is_file() else ""
    except OSError:
        existing = ""
    if 'Super+v"' in existing or "Super+v " in existing:
        target_ok = True
    else:
        target_ok = False
    if not target_ok:
        block = (
            "\n# Win+V = start/stop voice listening\n"
            f'key "Super+v"\t\t{helper}\n'
            f'key "Super+V"\t\t{helper}\n'
        )
        try:
            keys.write_text(existing.rstrip() + block, encoding="utf-8")
        except OSError:
            return
        try:
            import subprocess

            subprocess.run(
                ["icesh", "keys"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except Exception:
            pass


_TOGGLE_SCRIPT = """#!/bin/sh
export LANG="${LANG:-C.UTF-8}"
export LC_ALL="${LC_ALL:-C.UTF-8}"
export PYTHONIOENCODING=utf-8
export PICOSOUL_STATE_DIR="${PICOSOUL_STATE_DIR:-/var/lib/picosoul}"
export PICOSOUL_PAYLOAD_MOUNT="${PICOSOUL_PAYLOAD_MOUNT:-/run/picosoul/payload}"
ROOT="${PICOSOUL_PAYLOAD_MOUNT}/opt/picosoul"
STATE_VENDOR="${PICOSOUL_STATE_DIR}/vendor"
if [ -d "$ROOT/src/osagent" ]; then
  export PYTHONPATH="${STATE_VENDOR}:${ROOT}/vendor:${ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"
fi
exec python3 -m osagent --voice-toggle
"""
