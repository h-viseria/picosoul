"""Local HTTP server for PicoSoul Settings HTML UI (stdlib only)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from osagent.settings.core import (
    SETTINGS_PORT,
    apply_default_apps,
    get_snapshot,
    set_cloud_oauth,
    set_deep_agent,
    set_default_app,
    set_llm,
    set_telegram,
    set_voice,
    set_wallpaper,
)

_STATIC = Path(__file__).resolve().parent / "static"
_httpd: ThreadingHTTPServer | None = None
_serve_thread: threading.Thread | None = None
_lock = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    server_version = "PicoSoulSettings/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        return  # quiet

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        if path in {"/", "/index.html"}:
            return self._file("index.html", "text/html; charset=utf-8")
        if path == "/app.css":
            return self._file("app.css", "text/css; charset=utf-8")
        if path == "/app.js":
            return self._file("app.js", "application/javascript; charset=utf-8")
        if path == "/api/snapshot":
            return self._json(200, get_snapshot(reveal_secrets=False))
        if path == "/api/health":
            return self._json(200, {"ok": True, "service": "picosoul-settings"})
        self._json(404, {"ok": False, "message": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return self._json(400, {"ok": False, "message": "Invalid JSON"})
        if not isinstance(body, dict):
            return self._json(400, {"ok": False, "message": "JSON object required"})

        if path == "/api/llm":
            return self._json(200, set_llm(body))
        if path == "/api/voice":
            return self._json(200, set_voice(body))
        if path == "/api/telegram":
            return self._json(200, set_telegram(body))
        if path == "/api/deep_agent":
            return self._json(200, set_deep_agent(body))
        if path == "/api/cloud":
            return self._json(200, set_cloud_oauth(body))
        if path == "/api/defaults":
            return self._json(
                200,
                set_default_app(
                    str(body.get("category") or ""),
                    str(body.get("app") or ""),
                    apply=bool(body.get("apply", True)),
                ),
            )
        if path == "/api/defaults/apply":
            return self._json(200, apply_default_apps())
        if path == "/api/desktop/wallpaper":
            return self._json(
                200,
                set_wallpaper(
                    str(body.get("path") or "") or None,
                    solid_only=bool(body.get("solid_only")),
                ),
            )
        self._json(404, {"ok": False, "message": "Not found"})

    def _file(self, name: str, content_type: str) -> None:
        path = _STATIC / name
        if not path.is_file():
            return self._json(
                404,
                {
                    "ok": False,
                    "message": f"Missing UI file {name} (is settings/static in the payload?)",
                    "path": str(path),
                },
            )
        data = path.read_bytes()
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _open_browser(url: str) -> None:
    import os
    import shutil

    if os.name == "nt":
        try:
            import webbrowser

            webbrowser.open(url)
        except Exception:
            pass
        return

    # Prefer a real browser binary — xdg-open alone often no-ops with no default browser
    candidates: list[list[str]] = []
    for bin_name in (
        "picosurf",
        "brave-browser",
        "brave",
        "firefox-esr",
        "firefox",
        "chromium",
        "chromium-browser",
        "google-chrome",
        "xdg-open",
    ):
        path = shutil.which(bin_name)
        if path:
            candidates.append([path, url])
    opened = False
    for cmd in candidates:
        try:
            from osagent.gui_spawn import popen_gui

            popen_gui(cmd)
            opened = True
            break
        except OSError:
            continue
    if not opened:
        print(
            "  No browser found to open Settings. Install Brave/Firefox, then visit:",
            flush=True,
        )
        print(f"  {url}", flush=True)


def ensure_server(*, port: int = SETTINGS_PORT) -> str:
    """Start background HTTP server once; return UI URL. Safe to call repeatedly."""
    global _httpd, _serve_thread
    with _lock:
        if _httpd is not None:
            return f"http://127.0.0.1:{_httpd.server_address[1]}/"
        httpd = ThreadingHTTPServer(("127.0.0.1", int(port)), _Handler)
        httpd.allow_reuse_address = True
        _httpd = httpd
        t = threading.Thread(
            target=httpd.serve_forever,
            name="picosoul-settings",
            daemon=True,
        )
        _serve_thread = t
        t.start()
        return f"http://127.0.0.1:{port}/"


def serve_blocking(*, port: int = SETTINGS_PORT, open_browser: bool = True) -> None:
    """
    Run settings UI for a desktop launcher / CLI.
    Starts exactly one server (no double-bind), opens the browser, then blocks.
    """
    url = ensure_server(port=port)
    # Give the listen socket a tick before Brave connects
    time.sleep(0.35)
    print(f"PicoSoul Settings → {url}", flush=True)
    print("Leave this window open while using Settings. Ctrl+C to stop.", flush=True)
    print("If no browser window opens, paste the URL above into Firefox/Brave.", flush=True)
    if open_browser:
        _open_browser(url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        global _httpd
        with _lock:
            if _httpd is not None:
                try:
                    _httpd.shutdown()
                except Exception:
                    pass
                try:
                    _httpd.server_close()
                except Exception:
                    pass
                _httpd = None


# Back-compat name used by older call sites
def serve_forever(*, port: int = SETTINGS_PORT) -> None:
    serve_blocking(port=port, open_browser=False)
