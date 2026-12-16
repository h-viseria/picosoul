"""Local LLM via llama.cpp server (OpenAI-compatible HTTP)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

from osagent.config import AppConfig
from osagent.paths import external_dir, writable_state_dir
from osagent.providers.base import ChatMessage, ChatResult, LLMProvider, ToolSpec
from osagent.providers.openai_compat import OpenAICompatProvider


def find_llama_server() -> Path | None:
    """Locate a llama-server binary that can run on this OS (do not pick .exe under Linux)."""
    from osagent.paths import llama_bin_dir

    if sys.platform.startswith("linux"):
        names = {"llama-server", "server"}
    elif sys.platform == "darwin":
        names = {"llama-server", "server"}
    else:
        names = {"llama-server.exe", "llama-server", "server.exe", "server"}

    search_roots: list[Path] = [
        llama_bin_dir(),
        Path("/var/lib/picosoul/llama.cpp"),
        Path.home() / ".local" / "share" / "picosoul" / "llama.cpp",
        external_dir() / "llama.cpp",
    ]
    for root in search_roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.name.lower() not in {n.lower() for n in names}:
                continue
            # Skip Windows PE binaries when running under Linux/WSL
            if sys.platform.startswith("linux") and path.suffix.lower() == ".exe":
                continue
            return path
    which = shutil.which("llama-server")
    if which:
        return Path(which)
    if not sys.platform.startswith("linux"):
        which = shutil.which("llama-server.exe")
        if which:
            return Path(which)
    return None


def _wsl_windows_host_ip() -> str | None:
    """Return Windows host IP from /etc/resolv.conf nameserver (WSL2)."""
    try:
        text = Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("nameserver"):
            parts = line.split()
            if len(parts) >= 2 and parts[1] not in {"127.0.0.1", "::1"}:
                return parts[1]
    return None


def _load_timeout_sec(model: Path) -> float:
    """Large GGUFs on USB can take several minutes to mmap/load."""
    try:
        mb = model.stat().st_size / (1024 * 1024)
    except OSError:
        mb = 0
    return float(min(900, max(180, int(mb * 2) + 60)))


def _mem_available_mb() -> int | None:
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1]) // 1024
                except ValueError:
                    return None
    return None


# Agent system prompt + tools is ~2–3k tokens; never run below this.
_MIN_CTX = 4096


def _strip_ctx_args(extra: list[str]) -> list[str]:
    out: list[str] = []
    skip_next = False
    for a in extra:
        if skip_next:
            skip_next = False
            continue
        if a == "-c":
            skip_next = True
            continue
        if a.startswith("-c="):
            continue
        out.append(a)
    return out


def _server_argv(
    server: Path,
    model: Path,
    local,
    *,
    context_size: int | None = None,
) -> list[str]:
    """Build llama-server argv; keep context ≥4096 (prompt alone exceeds 2048)."""
    from osagent.config import clamp_context_size, context_size_from_extra_args

    cmd = [
        str(server),
        "-m",
        str(model),
        "--host",
        local.host,
        "--port",
        str(local.port),
    ]
    extra = (local.extra_args or "").strip().split()
    mem = _mem_available_mb()
    if context_size is not None:
        want = clamp_context_size(context_size)
    else:
        want = context_size_from_extra_args(local.extra_args or "", default=_MIN_CTX)

    # Low RAM: allow 4096 only (not 2048 — tool catalog will not fit)
    if mem is not None and mem < 5500 and want > _MIN_CTX:
        want = _MIN_CTX
        print(
            f"  Low RAM (~{mem} MiB available) — using context {want} "
            "(agent prompt needs ≥4096; 2048 is too small).",
            flush=True,
        )
    want = max(want, _MIN_CTX)
    extra = _strip_ctx_args(extra)
    extra.extend(["-c", str(want)])
    # Cap threads to real CPUs (E1 often has 2) — oversubscription tanks speed
    if not any(a == "-t" or a.startswith("-t=") or a == "--threads" for a in extra):
        threads = os.cpu_count() or 2
        threads = max(1, min(int(threads), 4))
        extra.extend(["-t", str(threads)])
    cmd.extend(extra)
    return cmd


class LocalLlamaProvider(LLMProvider):
    """Starts llama-server if needed, then talks OpenAI-compat HTTP."""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self._proc: subprocess.Popen[str] | None = None
        self._log_fp = None
        local = cfg.llm.local
        self._base = f"http://{local.host}:{local.port}/v1"
        model_name = Path(local.model_path).name or "local"
        # Prompt is large; leave generation headroom inside 4096 ctx.
        # Weak CPUs (AMD E1 etc.) need a long HTTP timeout — prompt eval alone
        # for the tool catalog can take minutes before the first token.
        max_tokens = min(int(cfg.llm.max_tokens), 512)
        self._inner = OpenAICompatProvider(
            base_url=self._base,
            model=model_name,
            api_key="local",
            max_tokens=max_tokens,
            temperature=cfg.llm.temperature,
            timeout=600.0,
            label="local-llama",
            send_native_tools=bool(local.native_tools),
            sanitize_tool_names=True,
            max_tool_desc_chars=48,
        )

    def describe(self) -> str:
        mode = "native-tools" if self.cfg.llm.local.native_tools else "text-TOOL"
        return (
            f"local-llama: model_path={self.cfg.llm.local.model_path} "
            f"endpoint={self._base} mode={mode}"
        )

    def _endpoint(self, path: str) -> str:
        host = self.cfg.llm.local.host
        port = self.cfg.llm.local.port
        return f"http://{host}:{port}{path}"

    def _log_path(self) -> Path:
        try:
            from osagent.llama_download import llama_server_log_path

            return llama_server_log_path()
        except Exception:
            return writable_state_dir() / "llama-server.log"

    def _tail_log(self, n: int = 40) -> str:
        path = self._log_path()
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-n:])
        except OSError:
            return ""

    def _health_state(self) -> str:
        """Return: ready | loading | down"""
        try:
            with httpx.Client(timeout=3.0) as client:
                try:
                    r = client.get(self._endpoint("/health"))
                except (httpx.HTTPError, OSError):
                    return "down"

                if r.status_code == 200:
                    try:
                        data = r.json()
                        status = str(
                            (data.get("status") if isinstance(data, dict) else "")
                            or ""
                        ).lower()
                        if "load" in status:
                            return "loading"
                    except (json.JSONDecodeError, ValueError, TypeError):
                        pass
                    return "ready"

                if r.status_code == 503:
                    return "loading"

                if r.status_code in {404, 405}:
                    try:
                        m = client.get(self._endpoint("/v1/models"))
                        if m.status_code == 200:
                            data = m.json()
                            models = data.get("data") if isinstance(data, dict) else None
                            if isinstance(models, list) and models:
                                return "ready"
                            return "loading"
                    except (httpx.HTTPError, OSError, json.JSONDecodeError, ValueError):
                        return "down"
                return "down"
        except (httpx.HTTPError, OSError):
            return "down"

    def _healthy(self) -> bool:
        return self._health_state() == "ready"

    def _wait_until_ready(self, *, deadline: float, label: str = "model") -> None:
        printed = False
        while time.time() < deadline:
            state = self._health_state()
            if state == "ready":
                if printed:
                    print("  llama-server ready.", flush=True)
                return
            if state == "loading" and not printed:
                print(
                    f"  Waiting for llama-server to finish loading {label} "
                    "(large GGUFs can take a few minutes)…",
                    flush=True,
                )
                printed = True
            if self._proc is not None and self._proc.poll() is not None:
                tail = self._tail_log()
                msg = (
                    f"llama-server exited early (code {self._proc.returncode})."
                )
                if tail:
                    msg += f"\n--- llama-server.log (tail) ---\n{tail}"
                # Common: old binary vs Qwen3.5
                low = tail.lower()
                if (
                    "unknown model architecture" in low
                    or "failed to load" in low
                    or "qwen35" in low
                    or "wrong array length" in low
                ):
                    msg += (
                        "\nThis usually means llama-server is too old for Qwen3.5 "
                        "(need build ≥ b9180). Delete "
                        "/var/lib/picosoul/llama.cpp and retry to re-download."
                    )
                raise RuntimeError(msg)
            time.sleep(1.0)
        raise RuntimeError(
            "Timed out waiting for llama-server to finish loading the model.\n"
            "Tip: wait longer on USB/slow CPUs, or use a smaller GGUF / more RAM.\n"
            f"Log: {self._log_path()}"
        )

    def _resolve_server(self) -> Path:
        server = find_llama_server()
        if sys.platform.startswith("linux"):
            try:
                from osagent.llama_download import (
                    MIN_BUILD_FOR_QWEN35,
                    ensure_linux_llama_server,
                    probe_llama_build,
                )

                need_upgrade = server is None
                if server is not None:
                    build = probe_llama_build(server)
                    if build is not None and build < MIN_BUILD_FOR_QWEN35:
                        need_upgrade = True
                    elif build is None and "picosoul" in str(server):
                        need_upgrade = True
                if need_upgrade:
                    # Thin payload has no binary — fetch ubuntu-x64 automatically
                    upgraded = ensure_linux_llama_server(auto_yes=True)
                    if upgraded is not None:
                        server = upgraded
            except Exception as exc:  # noqa: BLE001
                print(f"llama-server download helper failed: {exc}", file=sys.stderr)

        if server is None:
            hint = ""
            if sys.platform.startswith("linux"):
                host_ip = _wsl_windows_host_ip()
                from osagent.llama_download import FALLBACK_URL, MIN_BUILD_FOR_QWEN35

                hint = (
                    "\nLinux llama-server is not bundled in the thin payload.\n"
                    "Fix (pick one):\n"
                    f"  1) Auto: restart agent / say 'download model' "
                    f"(needs GitHub; ≥ b{MIN_BUILD_FOR_QWEN35} for Qwen3.5)\n"
                    "  2) Manual:\n"
                    f"       sudo mkdir -p /var/lib/picosoul/llama.cpp && cd /tmp &&\n"
                    f"       curl -fL -o llama.tgz '{FALLBACK_URL}' &&\n"
                    "       sudo tar -xzf llama.tgz -C /var/lib/picosoul/llama.cpp &&\n"
                    "       sudo chmod +x /var/lib/picosoul/llama.cpp/*/llama-server "
                    "/var/lib/picosoul/llama.cpp/llama-server 2>/dev/null; true\n"
                    "  3) WSL: run Windows osagent.exe and set [llm.local] host to "
                    f"\"{host_ip or 'WINDOWS_HOST_IP'}\"\n"
                    "  4) Or set llm.provider = \"api\" / \"anthropic\" for cloud\n"
                )
            raise RuntimeError(
                "llama-server not found for this OS. "
                "Install a native binary or download when prompted." + hint
            )
        return server

    def _free_stale_llama_port(self) -> None:
        """Drop leftover llama-server holding our port (common after LLM switch)."""
        try:
            subprocess.run(
                ["pkill", "-f", "llama-server"],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except Exception:
            pass
        time.sleep(0.8)

    def ensure_server(self) -> None:
        if self._healthy():
            return

        if self._health_state() == "loading":
            model = Path(self.cfg.llm.local.model_path)
            self._wait_until_ready(
                deadline=time.time() + _load_timeout_sec(model),
                label=model.name or "GGUF",
            )
            return

        model = Path(self.cfg.llm.local.model_path)
        if not model.is_file():
            raise RuntimeError(
                f"Local model not found: {model}\n"
                "Place a GGUF at that path (or change llm.local.model_path), "
                "or set llm.provider = \"api\" in config/config.toml."
            )

        server = self._resolve_server()
        local = self.cfg.llm.local
        cmd = _server_argv(
            server,
            model,
            local,
            context_size=self.cfg.llm.resolved_context_size(),
        )

        def _start_once() -> None:
            log_path = self._log_path()
            log_path.parent.mkdir(parents=True, exist_ok=True)
            if self._log_fp is not None:
                try:
                    self._log_fp.close()
                except OSError:
                    pass
            self._log_fp = open(log_path, "w", encoding="utf-8", errors="replace")

            print(f"  Starting llama-server ({model.name})…", flush=True)
            print(f"  (log: {log_path})", flush=True)
            self._proc = subprocess.Popen(
                cmd,
                stdout=self._log_fp,
                stderr=subprocess.STDOUT,
                text=True,
            )
            self._wait_until_ready(
                deadline=time.time() + _load_timeout_sec(model),
                label=model.name,
            )

        try:
            _start_once()
        except RuntimeError as exc:
            if sys.platform.startswith("linux") and server.suffix.lower() == ".exe":
                raise RuntimeError(
                    "Cannot run Windows .exe under Linux/WSL — "
                    "point [llm.local] host at the Windows IP or install a Linux build."
                ) from None
            blob = (str(exc) + "\n" + self._tail_log()).lower()
            if (
                "address already in use" in blob
                or "errno 98" in blob
                or "eaddrinuse" in blob
            ):
                # Another llama-server (or zombie) holds the port — reuse if healthy,
                # otherwise free and retry once.
                if self._healthy():
                    print(
                        "  Port already in use — reusing the running llama-server.",
                        flush=True,
                    )
                    return
                print(
                    "  Port busy (Address already in use) — "
                    "stopping stale llama-server and retrying…",
                    flush=True,
                )
                self.shutdown()
                self._free_stale_llama_port()
                if self._healthy():
                    return
                try:
                    _start_once()
                    return
                except RuntimeError as exc2:
                    raise RuntimeError(
                        f"{exc2}\n"
                        "Tip: free the port with: pkill -f llama-server\n"
                        "Or switch to cloud LLM in Settings (no local server)."
                    ) from None
            raise

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
    ) -> ChatResult:
        self.ensure_server()
        use_tools = tools if self.cfg.llm.local.native_tools else None
        last_exc: Exception | None = None
        for attempt in range(1, 9):
            try:
                return self._inner.chat(messages, tools=use_tools)
            except RuntimeError as exc:
                last_exc = exc
                text = str(exc).lower()
                # Old server still on -c 2048 from a previous session
                if (
                    "context size" in text
                    or "n_ctx" in text
                    or ("token" in text and "exceed" in text)
                    or "while limit is" in text
                ):
                    ctx = self.cfg.llm.resolved_context_size()
                    print(
                        f"  Context window too small — restarting llama-server "
                        f"with -c {ctx}…",
                        flush=True,
                    )
                    self.shutdown()
                    # Free the port if an external/old process holds it
                    try:
                        run = __import__("subprocess").run
                        run(
                            ["pkill", "-f", "llama-server"],
                            capture_output=True,
                            timeout=10,
                            check=False,
                        )
                    except Exception:
                        pass
                    time.sleep(1.0)
                    self.ensure_server()
                    continue
                if (
                    "503" not in text
                    and "unavailable" not in text
                    and "loading" not in text
                ):
                    raise
                if attempt == 1:
                    print("  Model still loading — waiting before retry…", flush=True)
                time.sleep(min(2.0 * attempt, 8.0))
                if not self._healthy():
                    model = Path(self.cfg.llm.local.model_path)
                    self._wait_until_ready(
                        deadline=time.time() + _load_timeout_sec(model),
                        label=model.name or "GGUF",
                    )
        assert last_exc is not None
        raise last_exc

    def shutdown(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
        if self._log_fp is not None:
            try:
                self._log_fp.close()
            except OSError:
                pass
            self._log_fp = None


def llama_server_available() -> bool:
    return find_llama_server() is not None or shutil.which("llama-server") is not None
