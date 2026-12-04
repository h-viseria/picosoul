"""Local LLM via llama.cpp server (OpenAI-compatible HTTP)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

from osagent.config import AppConfig
from osagent.paths import external_dir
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
    # ~2s/MB floor 180s, cap 15 min (Qwen ~4–8GB on slow USB)
    return float(min(900, max(180, int(mb * 2) + 60)))


class LocalLlamaProvider(LLMProvider):
    """Starts llama-server if needed, then talks OpenAI-compat HTTP."""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self._proc: subprocess.Popen[str] | None = None
        local = cfg.llm.local
        self._base = f"http://{local.host}:{local.port}/v1"
        # llama-server ignores model name; use file stem for clarity
        model_name = Path(local.model_path).name or "local"
        # Keep generation headroom inside the loaded context window
        max_tokens = min(int(cfg.llm.max_tokens), 1024)
        self._inner = OpenAICompatProvider(
            base_url=self._base,
            model=model_name,
            api_key="local",
            max_tokens=max_tokens,
            temperature=cfg.llm.temperature,
            label="local-llama",
            send_native_tools=bool(local.native_tools),
            sanitize_tool_names=True,
            max_tool_desc_chars=120,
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

    def _health_state(self) -> str:
        """
        Return: ready | loading | down
        Prefer /health (llama.cpp returns 503 while loading the GGUF).
        Do not treat /v1/models alone as ready — it can answer before the model loads.
        """
        try:
            with httpx.Client(timeout=3.0) as client:
                try:
                    r = client.get(self._endpoint("/health"))
                except (httpx.HTTPError, OSError):
                    return "down"

                if r.status_code == 200:
                    # Some builds return {"status":"ok"} / {"status":"loading model"}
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
                    body = (r.text or "").lower()
                    if "load" in body or "unavailable" in body:
                        return "loading"
                    return "loading"

                # Older builds: no /health — fall back carefully
                if r.status_code in {404, 405}:
                    try:
                        m = client.get(self._endpoint("/v1/models"))
                        if m.status_code == 200:
                            data = m.json()
                            models = data.get("data") if isinstance(data, dict) else None
                            if isinstance(models, list) and models:
                                return "ready"
                            # Empty list often means still starting
                            return "loading"
                    except (httpx.HTTPError, OSError, json.JSONDecodeError, ValueError):
                        return "down"
                return "down"
        except (httpx.HTTPError, OSError):
            return "down"

    def _healthy(self) -> bool:
        return self._health_state() == "ready"

    def _wait_until_ready(self, *, deadline: float, label: str = "model") -> None:
        last = ""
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
                err = ""
                try:
                    err = (self._proc.stderr.read() or "")[:800]
                except Exception:
                    pass
                msg = (
                    f"llama-server exited early (code {self._proc.returncode})."
                )
                if err:
                    msg += f"\n{err.strip()}"
                raise RuntimeError(msg)
            if state != last:
                last = state
            time.sleep(1.0)
        raise RuntimeError(
            "Timed out waiting for llama-server to finish loading the model.\n"
            "Tip: wait longer on USB/slow CPUs, or use a smaller GGUF / more RAM."
        )

    def ensure_server(self) -> None:
        if self._healthy():
            return

        # Server already up but still loading (previous start / external process)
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

        server = find_llama_server()
        if server is None and sys.platform.startswith("linux"):
            # PicoSoul live / WSL: offer official ubuntu-x64 llama-server download
            try:
                from osagent.llama_download import ensure_linux_llama_server

                server = ensure_linux_llama_server(auto_yes=False)
            except Exception as exc:  # noqa: BLE001
                print(f"llama-server download helper failed: {exc}", file=sys.stderr)
                server = None
        if server is None:
            hint = ""
            if sys.platform.startswith("linux"):
                host_ip = _wsl_windows_host_ip()
                hint = (
                    "\nLinux llama-server is not bundled in the thin payload.\n"
                    "Options:\n"
                    "  1) Answer Yes when prompted to download the official ubuntu-x64 build\n"
                    "  2) Place llama-server in /var/lib/picosoul/llama.cpp or on PATH\n"
                    "  3) WSL: run Windows osagent.exe and set [llm.local] host to "
                    f"\"{host_ip or 'WINDOWS_HOST_IP'}\"\n"
                    "  4) Set llm.provider = \"api\" for a cloud model\n"
                )
            raise RuntimeError(
                "llama-server not found for this OS. "
                "Install a native binary or download when prompted." + hint
            )

        local = self.cfg.llm.local
        cmd = [
            str(server),
            "-m",
            str(model),
            "--host",
            local.host,
            "--port",
            str(local.port),
        ]
        extra = local.extra_args.strip().split()
        if extra:
            cmd.extend(extra)

        print(f"  Starting llama-server ({model.name})…", flush=True)
        # Capture stderr so failures are diagnosable (exe on Linux, bad model, …)
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self._wait_until_ready(
                deadline=time.time() + _load_timeout_sec(model),
                label=model.name,
            )
        except RuntimeError:
            if (
                sys.platform.startswith("linux")
                and server.suffix.lower() == ".exe"
            ):
                raise RuntimeError(
                    "Cannot run Windows .exe under Linux/WSL — "
                    "point [llm.local] host at the Windows IP or install a Linux build."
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
        # Retry brief 503s if the model finished health-check but still warms up
        last_exc: Exception | None = None
        for attempt in range(1, 9):
            try:
                return self._inner.chat(messages, tools=use_tools)
            except RuntimeError as exc:
                last_exc = exc
                text = str(exc).lower()
                if "503" not in text and "unavailable" not in text and "loading" not in text:
                    raise
                if attempt == 1:
                    print(
                        "  Model still loading — waiting before retry…",
                        flush=True,
                    )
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


def llama_server_available() -> bool:
    return find_llama_server() is not None or shutil.which("llama-server") is not None
