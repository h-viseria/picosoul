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
    from osagent.settings.http_server import serve_forever

    if args.serve_only:
        if not args.no_browser:
            open_settings_ui(port=args.port, open_browser=True)
        serve_forever(port=args.port)
        return 0

    info = open_settings_ui(port=args.port, open_browser=not args.no_browser)
    print(info.get("message") or info)
    # Keep process alive briefly so threaded server stays up when launched from desktop
    serve_forever(port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
