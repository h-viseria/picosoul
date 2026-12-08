"""Persist successful debug/repair sequences for package install/uninstall."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from osagent.paths import writable_state_dir

_LOCK = threading.RLock()
_CACHE: dict[str, Any] | None = None
_STORE_NAME = "learned_playbooks.json"


def _store_path() -> Path:
    return writable_state_dir() / _STORE_NAME


def _load() -> dict[str, Any]:
    global _CACHE
    with _LOCK:
        if _CACHE is not None:
            return _CACHE
        path = _store_path()
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("playbooks"), list):
                    _CACHE = data
                    return _CACHE
            except (OSError, json.JSONDecodeError):
                pass
        _CACHE = {"version": 1, "playbooks": []}
        return _CACHE


def _save(data: dict[str, Any]) -> None:
    global _CACHE
    path = _store_path()
    payload = json.dumps(data, indent=2, ensure_ascii=True) + "\n"

    def _write(target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        try:
            tmp.replace(target)
        except OSError:
            target.write_text(payload, encoding="utf-8")
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        _write(path)
    except OSError:
        path = writable_state_dir() / _STORE_NAME
        try:
            _write(path)
        except OSError:
            return
    _CACHE = data


def record_playbook(
    *,
    domain: str,
    error_class: str,
    repairs: list[str],
    packages: list[str] | None = None,
) -> bool:
    """Remember repairs that unblocked a failed install/uninstall."""
    domain = (domain or "").strip()
    error_class = (error_class or "unknown").strip() or "unknown"
    repairs = [r for r in (repairs or []) if r]
    if not domain or not repairs:
        return False
    pkg_hint = ",".join((packages or [])[:4])

    with _LOCK:
        data = _load()
        books: list[dict[str, Any]] = list(data.get("playbooks") or [])
        for entry in books:
            if (
                entry.get("domain") == domain
                and entry.get("error_class") == error_class
                and entry.get("packages_hint") == pkg_hint
            ):
                entry["repairs"] = repairs
                entry["hits"] = int(entry.get("hits") or 0) + 1
                data["playbooks"] = books
                _save(data)
                return True
        books.append(
            {
                "domain": domain,
                "error_class": error_class,
                "packages_hint": pkg_hint,
                "repairs": repairs,
                "hits": 1,
            }
        )
        if len(books) > 200:
            books = books[-200:]
        data["playbooks"] = books
        _save(data)
        return True


def lookup_playbook(
    *,
    domain: str,
    error_class: str,
    packages: list[str] | None = None,
) -> list[str]:
    """Return prior repair steps for this failure class (best match first)."""
    domain = (domain or "").strip()
    error_class = (error_class or "unknown").strip() or "unknown"
    pkg_hint = ",".join((packages or [])[:4])
    data = _load()
    exact: list[str] = []
    class_only: list[str] = []
    for entry in data.get("playbooks") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("domain") != domain:
            continue
        if entry.get("error_class") != error_class:
            continue
        repairs = [str(r) for r in (entry.get("repairs") or []) if r]
        if not repairs:
            continue
        if entry.get("packages_hint") == pkg_hint:
            exact = repairs
            break
        if not class_only:
            class_only = repairs
    return exact or class_only
