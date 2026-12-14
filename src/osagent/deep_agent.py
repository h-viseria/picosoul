"""
Optional Deep Agent (Goose) — opt-in only; never intercepts the normal agent loop.

Enable in Settings (or say “enable deep agent”). Invoke with
“use deep agent …” / “deep agent: …”. Uses the same LLM already configured
in PicoSoul Settings (local llama-server, OpenAI-compatible API, or Anthropic).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from osagent.paths import writable_state_dir

_STORE = "deep_agent.json"

# “use deep agent for this: fix apt” / “deep agent: …” / “ask deep agent to …”
_INVOKE = re.compile(
    r"^\s*(?:"
    r"(?:please\s+|pls\s+)?"
    r"(?:use\s+|run\s+|ask\s+)?"
    r"deep\s*agent"
    r"(?:\s+for\s+(?:this|me))?"
    r"(?:\s+to)?"
    r"\s*[:\-]?\s*"
    r"|"
    r"goose\s*[:\-]\s*"
    r")(?P<task>.+?)\s*$",
    re.I | re.DOTALL,
)

_ENABLE = re.compile(
    r"^\s*(?:please\s+|pls\s+)?(?:enable|turn\s+on|switch\s+on)\s+deep\s*agent\s*[.!]?\s*$",
    re.I,
)
_DISABLE = re.compile(
    r"^\s*(?:please\s+|pls\s+)?(?:disable|turn\s+off|switch\s+off)\s+deep\s*agent\s*[.!]?\s*$",
    re.I,
)
_BARE_USE = re.compile(
    r"^\s*(?:please\s+|pls\s+)?(?:use\s+|run\s+)?deep\s*agent\s*[.!]?\s*$",
    re.I,
)


def _store_path() -> Path:
    return writable_state_dir() / _STORE


def _load() -> dict[str, Any]:
    path = _store_path()
    if not path.is_file():
        return {"enabled": False, "max_turns": 25, "timeout_sec": 600}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("enabled", False)
            data.setdefault("max_turns", 25)
            data.setdefault("timeout_sec", 600)
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"enabled": False, "max_turns": 25, "timeout_sec": 600}


def _save(data: dict[str, Any]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def is_enabled() -> bool:
    return bool(_load().get("enabled"))


def set_enabled(enabled: bool) -> dict[str, Any]:
    data = _load()
    data["enabled"] = bool(enabled)
    _save(data)
    return {
        "ok": True,
        "enabled": data["enabled"],
        "message": (
            "Deep Agent enabled. Say “use deep agent …” to run a task via Goose."
            if data["enabled"]
            else "Deep Agent disabled. Normal agent is unchanged."
        ),
        "path": str(_store_path()),
        "goose_installed": bool(find_goose()),
    }


def snapshot() -> dict[str, Any]:
    data = _load()
    goose = find_goose()
    return {
        "enabled": bool(data.get("enabled")),
        "max_turns": int(data.get("max_turns") or 25),
        "timeout_sec": int(data.get("timeout_sec") or 600),
        "path": str(_store_path()),
        "goose_path": goose,
        "goose_installed": bool(goose),
        "hint": (
            "Optional specialist. Enable here, then say “use deep agent <task>”. "
            "Uses your current LLM settings. Install Goose CLI if missing."
        ),
    }


def set_deep_agent(payload: dict[str, Any]) -> dict[str, Any]:
    data = _load()
    if "enabled" in payload:
        data["enabled"] = bool(payload.get("enabled"))
    if payload.get("max_turns") is not None:
        try:
            data["max_turns"] = max(1, min(100, int(payload["max_turns"])))
        except (TypeError, ValueError):
            pass
    if payload.get("timeout_sec") is not None:
        try:
            data["timeout_sec"] = max(60, min(3600, int(payload["timeout_sec"])))
        except (TypeError, ValueError):
            pass
    _save(data)
    return {
        "ok": True,
        "message": (
            "Deep Agent enabled."
            if data["enabled"]
            else "Deep Agent disabled."
        )
        + (
            f" Goose: {find_goose()}"
            if find_goose()
            else " Goose CLI not found on PATH — install before use."
        ),
        **snapshot(),
    }


GOOSE_CLI_SCRIPT_URL = (
    "https://github.com/aaif-goose/goose/releases/download/stable/download_cli.sh"
)


def find_goose() -> str | None:
    for name in ("goose", "goose.exe"):
        hit = shutil.which(name)
        if hit:
            return hit
    # Common user-local install locations
    home = Path.home()
    for cand in (
        home / ".local" / "bin" / "goose",
        home / "bin" / "goose",
        Path("/usr/local/bin/goose"),
        Path("/usr/bin/goose"),
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _goose_binary_candidates() -> list[Path]:
    home = Path.home()
    cands: list[Path] = [
        home / ".local" / "bin" / "goose",
        home / "bin" / "goose",
        Path("/usr/local/bin/goose"),
        Path("/usr/bin/goose"),
    ]
    which_hit = shutil.which("goose")
    if which_hit:
        cands.insert(0, Path(which_hit))
    # de-dupe preserving order
    seen: set[str] = set()
    out: list[Path] = []
    for p in cands:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def install_goose_cli(*, force: bool = False) -> Any:
    """
    Install Goose CLI via the official download_cli.sh (CONFIGURE=false).
    Same special-package pattern as PicoSurf — not an apt package name.
    """
    from osagent.tools.base import ToolResult

    existing = find_goose()
    if existing and not force:
        return ToolResult(
            ok=True,
            message=f"Goose CLI already installed → {existing}",
            data={"path": existing, "via": "goose_cli", "skipped": True},
        )

    curl = shutil.which("curl")
    if not curl:
        return ToolResult(
            ok=False,
            message="Goose CLI install needs curl on PATH.",
            data={"via": "goose_cli"},
        )

    env = os.environ.copy()
    env["CONFIGURE"] = "false"
    # Ensure user-local bin is preferred by the installer
    local_bin = str(Path.home() / ".local" / "bin")
    env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")

    print("  Installing Goose CLI (official download_cli.sh)…", flush=True)
    try:
        proc = subprocess.run(
            [curl, "-fsSL", GOOSE_CLI_SCRIPT_URL],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(
            ok=False,
            message="Goose CLI download timed out (curl).",
            data={"via": "goose_cli"},
        )
    except OSError as exc:
        return ToolResult(
            ok=False,
            message=f"Goose CLI download failed: {exc}",
            data={"via": "goose_cli"},
        )
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        err = (proc.stderr or proc.stdout or "").strip()[:400]
        return ToolResult(
            ok=False,
            message=f"Goose CLI script download failed: {err or 'empty response'}",
            data={"via": "goose_cli", "curl_code": proc.returncode},
        )

    try:
        run = subprocess.run(
            ["bash", "-s"],
            input=proc.stdout,
            capture_output=True,
            text=True,
            timeout=300,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(
            ok=False,
            message="Goose CLI install script timed out.",
            data={"via": "goose_cli"},
        )
    except OSError as exc:
        return ToolResult(
            ok=False,
            message=f"Goose CLI install failed: {exc}",
            data={"via": "goose_cli"},
        )

    hit = find_goose()
    if hit:
        tip = ""
        if local_bin not in (os.environ.get("PATH") or ""):
            tip = f" Add {local_bin} to PATH if `goose` is not found in new shells."
        return ToolResult(
            ok=True,
            message=f"Goose CLI installed → {hit}.{tip}",
            data={"path": hit, "via": "goose_cli", "force": force},
        )

    blob = ((run.stderr or "") + "\n" + (run.stdout or "")).strip()[:600]
    return ToolResult(
        ok=False,
        message=(
            "Goose CLI install finished but binary not found on PATH. "
            f"Detail: {blob or f'exit {run.returncode}'}"
        ),
        data={"via": "goose_cli", "exit_code": run.returncode},
    )


def uninstall_goose_cli(*, purge: bool = False) -> Any:
    """Remove Goose CLI binary; with purge also drop ~/.config/goose."""
    from osagent.tools.base import ToolResult

    removed: list[str] = []
    errors: list[str] = []
    for cand in _goose_binary_candidates():
        if not cand.is_file():
            continue
        try:
            cand.unlink()
            removed.append(str(cand))
        except OSError as exc:
            # system paths may need sudo
            if not os.access(cand.parent, os.W_OK):
                try:
                    r = subprocess.run(
                        ["sudo", "-n", "rm", "-f", str(cand)],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    if r.returncode == 0 and not cand.exists():
                        removed.append(str(cand))
                        continue
                    errors.append(
                        f"{cand}: sudo rm failed ({(r.stderr or r.stdout or '').strip()[:120]})"
                    )
                    continue
                except (OSError, subprocess.TimeoutExpired) as sexc:
                    errors.append(f"{cand}: {sexc}")
                    continue
            errors.append(f"{cand}: {exc}")

    purged_cfg = False
    if purge:
        cfg = Path.home() / ".config" / "goose"
        if cfg.exists():
            try:
                shutil.rmtree(cfg)
                purged_cfg = True
            except OSError as exc:
                errors.append(f"config: {exc}")

    still = find_goose()
    if removed and not still:
        msg = f"Goose CLI removed ({', '.join(removed)})."
        if purged_cfg:
            msg += " Purged ~/.config/goose."
        return ToolResult(
            ok=True,
            message=msg,
            data={"removed": removed, "purged_config": purged_cfg, "via": "goose_cli"},
        )
    if not removed and not still:
        return ToolResult(
            ok=True,
            message="Goose CLI was not installed.",
            data={"via": "goose_cli", "skipped": True},
        )
    if still and not removed:
        return ToolResult(
            ok=False,
            message=(
                f"Could not remove Goose CLI at {still}. "
                + ("; ".join(errors) if errors else "Permission denied?")
            ),
            data={"path": still, "via": "goose_cli", "errors": errors},
        )
    return ToolResult(
        ok=not still,
        message=(
            f"Partial Goose CLI uninstall. Removed: {removed or 'none'}. "
            f"Still present: {still or 'none'}. "
            + ("; ".join(errors) if errors else "")
        ).strip(),
        data={
            "removed": removed,
            "still": still,
            "purged_config": purged_cfg,
            "errors": errors,
            "via": "goose_cli",
        },
    )


def parse_deep_agent_utterance(text: str) -> dict[str, Any] | None:
    """
    Return a control dict if this utterance is Deep Agent related, else None.
    Keys: action=enable|disable|help|run, task?=str
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if _ENABLE.match(raw):
        return {"action": "enable"}
    if _DISABLE.match(raw):
        return {"action": "disable"}
    if _BARE_USE.match(raw):
        return {"action": "help"}
    m = _INVOKE.match(raw)
    if m:
        task = (m.group("task") or "").strip()
        if not task:
            return {"action": "help"}
        return {"action": "run", "task": task}
    return None


def _openai_host_and_path(base_url: str) -> tuple[str, str]:
    """
    Split OpenAI-compatible base URL into Goose OPENAI_HOST + OPENAI_BASE_PATH.

    Goose joins HOST + BASE_PATH (default v1/chat/completions). PicoSoul stores
    full bases like …/v1 or …/v1beta/openai/.
    """
    from urllib.parse import urlparse

    raw = (base_url or "").strip()
    if not raw:
        return "https://api.openai.com", "v1/chat/completions"
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw.rstrip("/") + "/")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = (parsed.path or "").strip("/")
    if not path:
        return origin, "v1/chat/completions"
    if path.endswith("chat/completions"):
        return origin, path
    return origin, f"{path}/chat/completions"


def build_goose_env(cfg: Any | None = None) -> tuple[dict[str, str], str | None]:
    """
    Map PicoSoul LLM settings → Goose env vars.
    Returns (env_updates, error_message).
    """
    if cfg is None:
        from osagent.config import load_config

        cfg = load_config()

    env: dict[str, str] = {
        "GOOSE_MODE": "auto",
        "GOOSE_CONTEXT_STRATEGY": "summarize",
        "GOOSE_DISABLE_KEYRING": "1",
        "GOOSE_DISABLE_SESSION_NAMING": "true",
        "GOOSE_CLI_MIN_PRIORITY": "0.2",
    }
    prov = (cfg.llm.provider or "local").strip().lower()

    if prov in {"anthropic", "claude"}:
        key = cfg.llm.anthropic.resolve_api_key()
        if not key:
            return {}, "Anthropic API key not set — configure LLM in Settings first."
        env["GOOSE_PROVIDER"] = "anthropic"
        env["GOOSE_MODEL"] = cfg.llm.anthropic.model or "claude-sonnet-4-5"
        env["ANTHROPIC_API_KEY"] = key
        return env, None

    if prov in {"api", "cloud"}:
        key = cfg.llm.api.resolve_api_key()
        if not key:
            return {}, "Cloud API key not set — configure LLM in Settings first."
        base = cfg.llm.api.base_url or "https://api.openai.com/v1"
        host, base_path = _openai_host_and_path(base)
        env["GOOSE_PROVIDER"] = "openai"
        env["GOOSE_MODEL"] = cfg.llm.api.model or "gpt-4o-mini"
        env["OPENAI_API_KEY"] = key
        env["OPENAI_HOST"] = host
        env["OPENAI_BASE_PATH"] = base_path
        return env, None

    # local → OpenAI-compatible llama-server
    host = (cfg.llm.local.host or "127.0.0.1").strip()
    port = int(cfg.llm.local.port or 8080)
    model = (cfg.llm.local.model_name or "local").split("(")[0].strip() or "local"
    api_path = (getattr(cfg.llm.local, "api_path", None) or "/v1/chat/completions").lstrip(
        "/"
    )
    env["GOOSE_PROVIDER"] = "openai"
    env["GOOSE_MODEL"] = model.replace(" ", "-")[:64] or "local"
    env["OPENAI_HOST"] = f"http://{host}:{port}"
    env["OPENAI_BASE_PATH"] = api_path
    env["OPENAI_API_KEY"] = os.environ.get("OPENAI_API_KEY") or "local"
    return env, None


def run_deep_agent(task: str, *, cfg: Any | None = None) -> dict[str, Any]:
    """Run Goose headless once with the given task. Does not touch the normal agent."""
    task = (task or "").strip()
    if not task:
        return {
            "ok": False,
            "message": (
                "[Deep Agent] Say what to do, e.g. "
                "“use deep agent explain why apt MergeList fails”."
            ),
        }
    if not is_enabled():
        return {
            "ok": False,
            "message": (
                "[Deep Agent] Disabled. Enable in Settings → Deep Agent, "
                "or say “enable deep agent”."
            ),
        }
    goose = find_goose()
    if not goose:
        return {
            "ok": False,
            "message": (
                "[Deep Agent] Goose CLI not found. Install with:\n"
                "  curl -fsSL https://github.com/block/goose/releases/download/"
                "stable/download_cli.sh | CONFIGURE=false bash\n"
                "Then ensure `goose` is on PATH and try again."
            ),
        }

    if cfg is None:
        from osagent.config import load_config

        cfg = load_config()

    # Ensure local llama-server is up when using local provider
    prov = (cfg.llm.provider or "local").strip().lower()
    if prov == "local":
        try:
            from osagent.providers.factory import create_provider_flexible

            # Side effect: starts/reuses local server if configured
            create_provider_flexible(cfg)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "message": f"[Deep Agent] Local LLM not ready: {exc}",
            }

    env_extra, err = build_goose_env(cfg)
    if err:
        return {"ok": False, "message": f"[Deep Agent] {err}"}

    data = _load()
    max_turns = int(data.get("max_turns") or 25)
    timeout = int(data.get("timeout_sec") or 600)
    env_extra["GOOSE_MAX_TURNS"] = str(max_turns)

    env = os.environ.copy()
    env.update(env_extra)

    prompt = (
        "You are PicoSoul Deep Agent (Goose). Prefer careful, reversible steps. "
        "On PicoSoul live Linux, be careful with apt/dpkg. "
        f"User task:\n{task}"
    )
    cmd = [
        goose,
        "run",
        "--no-session",
        "--max-turns",
        str(max_turns),
        "-t",
        prompt,
    ]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        return {"ok": False, "message": "[Deep Agent] Goose binary disappeared from PATH."}
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "message": f"[Deep Agent] Timed out after {timeout}s.",
        }
    except OSError as exc:
        return {"ok": False, "message": f"[Deep Agent] Failed to start Goose: {exc}"}

    out = (completed.stdout or "").strip()
    err_out = (completed.stderr or "").strip()
    body = out or err_out or f"(no output, exit {completed.returncode})"
    # Cap reply size for the PicoSoul terminal
    if len(body) > 8000:
        body = body[:8000] + "\n…(truncated)"
    ok = completed.returncode == 0
    prefix = "[Deep Agent]"
    if not ok:
        msg = f"{prefix} exit {completed.returncode}\n{body}"
    else:
        msg = f"{prefix}\n{body}"
    return {
        "ok": ok,
        "message": msg,
        "exit_code": completed.returncode,
        "goose": goose,
        "provider": env_extra.get("GOOSE_PROVIDER"),
        "model": env_extra.get("GOOSE_MODEL"),
    }


def handle_deep_agent_control(text: str, *, cfg: Any | None = None) -> str | None:
    """
    If utterance is Deep Agent control/run, handle it and return reply string.
    Return None if the normal agent should handle the utterance instead.
    """
    parsed = parse_deep_agent_utterance(text)
    if parsed is None:
        return None
    action = parsed.get("action")
    if action == "enable":
        r = set_enabled(True)
        goose = find_goose()
        extra = (
            f" Goose ready at {goose}."
            if goose
            else " Install Goose CLI before running tasks (see Deep Agent settings hint)."
        )
        return f"[Deep Agent] {r['message']}{extra}"
    if action == "disable":
        r = set_enabled(False)
        return f"[Deep Agent] {r['message']}"
    if action == "help":
        if not is_enabled():
            return (
                "[Deep Agent] Disabled. Say “enable deep agent” or turn it on in Settings, "
                "then: use deep agent <your task>"
            )
        return (
            "[Deep Agent] Enabled. Example: "
            "use deep agent diagnose why libwebkit install fails"
        )
    if action == "run":
        r = run_deep_agent(str(parsed.get("task") or ""), cfg=cfg)
        return str(r.get("message") or "[Deep Agent] No response.")
    return None
