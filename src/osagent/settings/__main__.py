"""python -m osagent.settings [--mcp] [--port N] [--no-browser]"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="osagent.settings", description="PicoSoul Settings")
    p.add_argument("--mcp", action="store_true", help="Run MCP stdio server")
    p.add_argument("--port", type=int, default=8765, help="HTTP UI port (default 8765)")
    p.add_argument("--no-browser", action="store_true", help="Do not open browser")
    p.add_argument(
        "--serve-only",
        action="store_true",
        help="Block on HTTP server (for desktop launcher)",
    )
    args = p.parse_args(argv)

    if args.mcp:
        from osagent.settings.mcp_server import run_stdio

        run_stdio()
        return 0

    from osagent.settings.core import open_settings_ui
    from osagent.settings.http_server import ensure_server, serve_blocking

    # Desktop / CLI: one server, keep process alive
    if args.serve_only:
        serve_blocking(port=args.port, open_browser=not args.no_browser)
        return 0

    # Default: same as serve-only (do not double-bind via open_settings_ui + serve)
    url = ensure_server(port=args.port)
    print(f"PicoSoul Settings → {url}")
    serve_blocking(port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
