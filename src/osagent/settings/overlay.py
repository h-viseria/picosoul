"""Read/write persistence config.local.toml without dropping other sections."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from osagent.paths import writable_state_dir

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


def overlay_path() -> Path:
    return writable_state_dir() / "config.local.toml"


def load_overlay() -> dict[str, Any]:
    path = overlay_path()
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return data if isinstance(data, dict) else {}


def save_overlay(data: dict[str, Any]) -> Path:
    path = overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_toml(data), encoding="utf-8")
    return path


def merge_overlay(updates: dict[str, Any]) -> Path:
    """Deep-merge updates into the persistence overlay and write it back."""
    current = load_overlay()
    merged = _deep_merge(current, updates)
    return save_overlay(merged)


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in overlay.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def dump_toml(data: dict[str, Any], *, prefix: str = "") -> str:
    """Minimal TOML writer for PicoSoul settings overlays."""
    lines: list[str] = []
    if not prefix:
        lines.append("# Written by PicoSoul Settings")
        lines.append("")
    scalars: list[tuple[str, Any]] = []
    tables: list[tuple[str, dict[str, Any]]] = []
    for key, value in data.items():
        if isinstance(value, dict):
            tables.append((str(key), value))
        else:
            scalars.append((str(key), value))
    if prefix and (scalars or tables):
        lines.append(f"[{prefix}]")
    for key, value in scalars:
        lines.append(f"{key} = {_toml_value(value)}")
    if scalars and tables:
        lines.append("")
    for i, (key, table) in enumerate(tables):
        child = f"{prefix}.{key}" if prefix else key
        chunk = dump_toml(table, prefix=child).rstrip()
        if chunk:
            lines.append(chunk)
            if i != len(tables) - 1:
                lines.append("")
    text = "\n".join(lines).rstrip() + "\n"
    return text


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if value is None:
        return '""'
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'
