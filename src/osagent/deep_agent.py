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


GOOSE_CLI_REPO = "aaif-goose/goose"
GOOSE_CLI_SCRIPT_URL = (
    f"https://github.com/{GOOSE_CLI_REPO}/releases/download/stable/download_cli.sh"
)
# Prefer .tar.gz (no bzip2 dep) then .tar.bz2; musl is more portable on thin live images.
_GOOSE_ARCHIVES: tuple[str, ...] = (
    "goose-{arch}-unknown-linux-gnu.tar.gz",
    "goose-{arch}-unknown-linux-gnu.tar.bz2",
    "goose-{arch}-unknown-linux-musl.tar.gz",
    "goose-{arch}-unknown-linux-musl.tar.bz2",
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


def _goose_cache_dir() -> Path:
    for cand in (
        Path("/var/lib/picosoul/cache"),
        Path("/tmp/picosoul-cache"),
        Path.home() / ".cache" / "picosoul",
        Path("/tmp"),
    ):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return cand
        except OSError:
            continue
    return Path("/tmp")


def _goose_bin_dir() -> Path:
    dest = Path.home() / ".local" / "bin"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        return dest
    except OSError:
        alt = Path("/usr/local/bin")
        if alt.is_dir() and os.access(alt, os.W_OK):
            return alt
        return dest


def _goose_arch() -> str:
    import platform

    m = (platform.machine() or "").lower()
    if m in {"aarch64", "arm64"}:
        return "aarch64"
    return "x86_64"


def _goose_resolve_tag() -> str:
    """Return a release tag like v1.63.0 (prefer API; fall back to stable)."""
    curl = shutil.which("curl")
    if curl:
        try:
            proc = subprocess.run(
                [
                    curl,
                    "-fsSL",
                    "--retry",
                    "2",
                    "--max-time",
                    "30",
                    f"https://api.github.com/repos/{GOOSE_CLI_REPO}/releases/latest",
                ],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                data = json.loads(proc.stdout)
                tag = str(data.get("tag_name") or "").strip()
                if tag:
                    return tag
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, TypeError):
            pass
    return "stable"


def _goose_download(url: str, dest: Path) -> tuple[bool, str]:
    """Download url → dest with curl (retry) then wget. Returns (ok, detail)."""
    if dest.is_file():
        try:
            dest.unlink()
        except OSError:
            pass
    curl = shutil.which("curl")
    if curl:
        try:
            proc = subprocess.run(
                [
                    curl,
                    "-fL",
                    "--retry",
                    "3",
                    "--retry-delay",
                    "2",
                    "--connect-timeout",
                    "20",
                    "--max-time",
                    "600",
                    "-o",
                    str(dest),
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=620,
                check=False,
            )
            if proc.returncode == 0 and dest.is_file() and dest.stat().st_size > 1_000_000:
                return True, f"curl ok ({dest.stat().st_size} bytes)"
            detail = (proc.stderr or proc.stdout or "").strip()[:300]
            return False, f"curl exit {proc.returncode}: {detail}"
        except subprocess.TimeoutExpired:
            return False, "curl timed out"
        except OSError as exc:
            return False, f"curl: {exc}"
    wget = shutil.which("wget")
    if wget:
        try:
            proc = subprocess.run(
                ["wget", "-O", str(dest), url],
                capture_output=True,
                text=True,
                timeout=620,
                check=False,
            )
            if proc.returncode == 0 and dest.is_file() and dest.stat().st_size > 1_000_000:
                return True, f"wget ok ({dest.stat().st_size} bytes)"
            return False, f"wget exit {proc.returncode}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"wget: {exc}"
    return False, "neither curl nor wget available"


def _goose_extract_binary(archive: Path, work: Path) -> Path | None:
    """Extract goose binary from tar.gz / tar.bz2 into work; return path or None."""
    work.mkdir(parents=True, exist_ok=True)
    for child in work.iterdir():
        try:
            if child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
        except OSError:
            pass
    name = archive.name.lower()
    if name.endswith(".tar.gz") or name.endswith(".tgz"):
        flags = "-xzf"
    elif name.endswith(".tar.bz2") or name.endswith(".tbz2"):
        flags = "-xjf"
    else:
        return None
    try:
        proc = subprocess.run(
            ["tar", flags, str(archive), "-C", str(work)],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        # bzip2 missing → try again only matters for bz2; caller may try gz next
        return None
    # Binary may be top-level or nested
    direct = work / "goose"
    if direct.is_file():
        return direct
    for found in work.rglob("goose"):
        if found.is_file() and os.access(found, os.X_OK):
            return found
        if found.is_file():
            return found
    return None


def install_goose_cli(*, force: bool = False) -> Any:
    """
    Install Goose CLI by downloading the GitHub release tarball into a writable
    cache (not CWD — live payload dirs often fail) and placing the binary in
    ~/.local/bin. Same special-package pattern as PicoSurf.
    """
    from osagent.tools.base import ToolResult

    existing = find_goose()
    if existing and not force:
        return ToolResult(
            ok=True,
            message=f"Goose CLI already installed → {existing}",
            data={"path": existing, "via": "goose_cli", "skipped": True},
        )

    if not shutil.which("tar"):
        return ToolResult(
            ok=False,
            message="Goose CLI install needs tar on PATH.",
            data={"via": "goose_cli"},
        )
    if not (shutil.which("curl") or shutil.which("wget")):
        return ToolResult(
            ok=False,
            message="Goose CLI install needs curl or wget on PATH.",
            data={"via": "goose_cli"},
        )

    arch = _goose_arch()
    tag = _goose_resolve_tag()
    cache = _goose_cache_dir()
    bin_dir = _goose_bin_dir()
    dest_bin = bin_dir / "goose"
    errors: list[str] = []

    print(
        f"  Installing Goose CLI ({tag}, {arch}) → cache {cache} …",
        flush=True,
    )

    tags_to_try = [tag]
    if tag != "stable":
        tags_to_try.append("stable")
    if "v1.63.0" not in tags_to_try:
        tags_to_try.append("v1.63.0")

    for try_tag in tags_to_try:
        for pattern in _GOOSE_ARCHIVES:
            fname = pattern.format(arch=arch)
            url = (
                f"https://github.com/{GOOSE_CLI_REPO}/releases/download/"
                f"{try_tag}/{fname}"
            )
            archive = cache / fname
            print(f"  Trying {try_tag}/{fname} …", flush=True)
            ok, detail = _goose_download(url, archive)
            if not ok:
                errors.append(f"{try_tag}/{fname}: {detail}")
                try:
                    archive.unlink(missing_ok=True)
                except OSError:
                    pass
                continue

            extract_dir = cache / f"goose_extract_{os.getpid()}"
            binary = _goose_extract_binary(archive, extract_dir)
            if binary is None:
                err = f"{try_tag}/{fname}: extract failed (need bzip2 for .bz2?)"
                errors.append(err)
                print(f"  {err}", flush=True)
                try:
                    shutil.rmtree(extract_dir, ignore_errors=True)
                except OSError:
                    pass
                continue

            try:
                # Avoid ETXTBSY if goose is running
                if dest_bin.is_file():
                    old = dest_bin.with_suffix(".old")
                    try:
                        dest_bin.replace(old)
                    except OSError:
                        pass
                shutil.copy2(binary, dest_bin)
                dest_bin.chmod(0o755)
                try:
                    dest_bin.with_suffix(".old").unlink(missing_ok=True)
                except OSError:
                    pass
            except OSError as exc:
                errors.append(f"install to {dest_bin}: {exc}")
                try:
                    shutil.rmtree(extract_dir, ignore_errors=True)
                except OSError:
                    pass
                continue
            finally:
                try:
                    shutil.rmtree(extract_dir, ignore_errors=True)
                    archive.unlink(missing_ok=True)
                except OSError:
                    pass

            tip = ""
            path_env = os.environ.get("PATH") or ""
            if str(bin_dir) not in path_env.split(os.pathsep):
                tip = (
                    f" Add {bin_dir} to PATH "
                    f'(e.g. export PATH="{bin_dir}:$PATH").'
                )
            # Make find_goose see it in this process even if PATH lacks it
            os.environ["PATH"] = str(bin_dir) + os.pathsep + path_env
            hit = find_goose() or str(dest_bin)
            return ToolResult(
                ok=True,
                message=f"Goose CLI installed → {hit}.{tip}",
                data={
                    "path": hit,
                    "via": "goose_cli",
                    "tag": try_tag,
                    "archive": fname,
                    "force": force,
                },
            )

    # Last resort: official script, but force CWD to writable cache
    print("  Falling back to official download_cli.sh in cache dir…", flush=True)
    script_ok, script_detail = _goose_download(
        GOOSE_CLI_SCRIPT_URL, cache / "download_cli.sh"
    )
    if script_ok:
        env = os.environ.copy()
        env["CONFIGURE"] = "false"
        env["GOOSE_BIN_DIR"] = str(bin_dir)
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
        try:
            run = subprocess.run(
                ["bash", str(cache / "download_cli.sh")],
                capture_output=True,
                text=True,
                timeout=600,
                env=env,
                cwd=str(cache),
                check=False,
            )
            hit = find_goose()
            if hit:
                return ToolResult(
                    ok=True,
                    message=f"Goose CLI installed → {hit} (via download_cli.sh).",
                    data={"path": hit, "via": "goose_cli_script"},
                )
            errors.append(
                ((run.stderr or "") + "\n" + (run.stdout or "")).strip()[:500]
                or f"script exit {run.returncode}"
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"script: {exc}")
    else:
        errors.append(f"script download: {script_detail}")

    return ToolResult(
        ok=False,
        message=(
            "Goose CLI install failed (GitHub download). "
            "Check network / disk space under /var/lib/picosoul/cache or /tmp. "
            f"Tried: {'; '.join(errors[:4])}"
        ),
        data={"via": "goose_cli", "errors": errors[:8]},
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
    # Same Settings context_size as local llama / API — stop Goose assuming 128k
    try:
        ctx = int(cfg.llm.resolved_context_size())
    except Exception:
        ctx = 4096
    env["GOOSE_CONTEXT_LIMIT"] = str(ctx)
    env["GOOSE_INPUT_LIMIT"] = str(ctx)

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
                "[Deep Agent] Goose CLI not found. Say “install goose” "
                "(or “install goose cli”) then try again."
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
