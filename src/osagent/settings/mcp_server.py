"""Minimal MCP stdio server for PicoSoul Settings (stdlib JSON-RPC).

Compatible with MCP tools/list + tools/call so Cursor/other agents can drive
the same settings backend as the HTML UI and osagent chat tools.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Callable

from osagent.settings.core import (
    apply_default_apps,
    get_snapshot,
    open_settings_ui,
    set_cloud_oauth,
    set_deep_agent,
    set_default_app,
    set_llm,
    set_telegram,
    set_voice,
    set_wallpaper,
)

SERVER_INFO = {"name": "picosoul-settings", "version": "1.0.0"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "settings_get",
        "description": "Get PicoSoul settings snapshot (LLM, Voice, default apps, desktop).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "settings_set_llm",
        "description": (
            "Configure LLM. provider=local|api|anthropic. "
            "Optional context_size (tokens, min 4096) shared by local llama, API, and Goose. "
            "Local presets: qwen25-1.5b|qwen25-0.5b|llama32-1b|qwen35-4b. "
            "API presets: gemini|groq|openrouter|openai + api_key. "
            "Anthropic: preset=claude-sonnet-4-5|… + api_key (Messages API)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "preset": {"type": "string"},
                "api_key": {"type": "string"},
                "base_url": {"type": "string"},
                "model": {"type": "string"},
                "context_size": {
                    "type": "integer",
                    "description": "Shared context window in tokens (4096–131072)",
                },
            },
            "required": ["provider"],
        },
    },
    {
        "name": "settings_set_voice",
        "description": (
            "Configure Voice STT. provider=local|cloud. "
            "Local Moonshine model=tiny_streaming|small_streaming|medium_streaming. "
            "Cloud preset=groq|openrouter|gemini|custom + api_key. "
            "Keys are kept per cloud preset when switching."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "preset": {"type": "string"},
                "local_model": {"type": "string"},
                "api_key": {"type": "string"},
                "base_url": {"type": "string"},
                "model": {"type": "string"},
            },
            "required": ["provider"],
        },
    },
    {
        "name": "settings_set_default_app",
        "description": (
            "Set default app for a file category "
            "(documents|spreadsheets|presentations|pdf|photos|audio|video)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string"},
                "app": {"type": "string"},
                "apply": {"type": "boolean"},
            },
            "required": ["category", "app"],
        },
    },
    {
        "name": "settings_apply_defaults",
        "description": "Apply default-app preferences via xdg-mime.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "settings_set_wallpaper",
        "description": "Set desktop wallpaper path, or solid_only=true for brand blue.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "solid_only": {"type": "boolean"},
            },
        },
    },
    {
        "name": "settings_open_ui",
        "description": "Open the PicoSoul Settings HTML page in the browser.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "settings_set_telegram",
        "description": (
            "Configure optional Telegram DM channel. "
            "enabled, bot_token, allow_from (numeric user ids), allow_destructive."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
                "bot_token": {"type": "string"},
                "allow_from": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "allow_destructive": {"type": "boolean"},
            },
        },
    },
    {
        "name": "settings_set_deep_agent",
        "description": (
            "Enable/disable optional Deep Agent (Goose). "
            "When enabled, chat: use deep agent <task>. Uses current LLM settings."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
                "max_turns": {"type": "integer"},
                "timeout_sec": {"type": "integer"},
            },
        },
    },
    {
        "name": "settings_set_cloud_oauth",
        "description": (
            "Cloud OAuth status only (plug-and-play; credentials are baked into "
            "the ISO — nothing is written to USB)."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "settings_get":
        return {"ok": True, "snapshot": get_snapshot(reveal_secrets=False)}
    if name == "settings_set_llm":
        return set_llm(arguments)
    if name == "settings_set_voice":
        return set_voice(arguments)
    if name == "settings_set_default_app":
        return set_default_app(
            str(arguments.get("category") or ""),
            str(arguments.get("app") or ""),
            apply=bool(arguments.get("apply", True)),
        )
    if name == "settings_apply_defaults":
        return apply_default_apps()
    if name == "settings_set_wallpaper":
        return set_wallpaper(
            str(arguments.get("path") or "") or None,
            solid_only=bool(arguments.get("solid_only")),
        )
    if name == "settings_open_ui":
        return open_settings_ui(open_browser=True)
    if name == "settings_set_telegram":
        return set_telegram(arguments)
    if name == "settings_set_deep_agent":
        return set_deep_agent(arguments)
    if name == "settings_set_cloud_oauth":
        return set_cloud_oauth(arguments)
    return {"ok": False, "message": f"Unknown tool: {name}"}


def _result_content(payload: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(payload, indent=2)
    return {"content": [{"type": "text", "text": text}], "isError": not payload.get("ok", True)}


def _handle(msg: dict[str, Any]) -> dict[str, Any] | None:
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    def reply(result: Any = None, error: dict[str, Any] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"jsonrpc": "2.0", "id": mid}
        if error is not None:
            out["error"] = error
        else:
            out["result"] = result
        return out

    if method == "initialize":
        return reply(
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        )
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return reply({})
    if method == "tools/list":
        return reply({"tools": TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        try:
            payload = _call_tool(name, args)
            return reply(_result_content(payload))
        except Exception as exc:  # noqa: BLE001
            return reply(
                _result_content({"ok": False, "message": str(exc)})
            )
    if mid is not None:
        return reply(error={"code": -32601, "message": f"Method not found: {method}"})
    return None


def run_stdio() -> None:
    """Read JSON-RPC lines from stdin, write responses to stdout."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        resp = _handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
