"""Ensure the configured local GGUF is present; prompt and download if missing."""

from __future__ import annotations

import os
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from osagent.config import AppConfig, LocalLLMConfig


def model_available(path: str | Path) -> bool:
    p = Path(path)
    return p.is_file() and p.stat().st_size > 1_000_000


def _format_bytes(n: int | float) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} TB"


def _which(name: str) -> str | None:
    from shutil import which

    return which(name)


def _try_sync_clock() -> None:
    """Live USBs often have a wrong RTC → TLS CERTIFICATE_VERIFY_FAILED."""
    if os.name == "nt":
        return
    # Best-effort; ignore failures
    if _which("timedatectl"):
        subprocess.run(
            ["timedatectl", "set-ntp", "true"],
            capture_output=True,
            timeout=15,
            check=False,
        )
    if _which("sudo"):
        subprocess.run(
            ["sudo", "-n", "timedatectl", "set-ntp", "true"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        if _which("sntp"):
            subprocess.run(
                ["sudo", "-n", "sntp", "-s", "pool.ntp.org"],
                capture_output=True,
                timeout=20,
                check=False,
            )
        elif _which("ntpdate"):
            subprocess.run(
                ["sudo", "-n", "ntpdate", "-u", "pool.ntp.org"],
                capture_output=True,
                timeout=20,
                check=False,
            )


def _download_with_curl(url: str, partial: Path) -> None:
    cmd = [
        "curl",
        "-fL",
        "--retry",
        "3",
        "--retry-delay",
        "2",
        "--connect-timeout",
        "30",
        "--max-time",
        "0",
        "-A",
        "osagent-model-download",
        "-o",
        str(partial),
        url,
    ]
    # Show progress when attached to a TTY
    if sys.stdin.isatty():
        cmd.insert(1, "-#")
    else:
        cmd.insert(1, "-sS")
    completed = subprocess.run(cmd, check=False)
    if completed.returncode != 0 or not partial.is_file() or partial.stat().st_size < 1000:
        raise RuntimeError(f"curl failed (exit {completed.returncode})")


def _download_with_wget(url: str, partial: Path) -> None:
    cmd = ["wget", "-O", str(partial), url]
    if sys.stdin.isatty():
        cmd[1:1] = ["--show-progress"]
    else:
        cmd[1:1] = ["-q"]
    completed = subprocess.run(cmd, check=False)
    if completed.returncode != 0 or not partial.is_file() or partial.stat().st_size < 1000:
        raise RuntimeError(f"wget failed (exit {completed.returncode})")


def _ssl_context() -> ssl.SSLContext:
    """Prefer system CAs; fall back to certifi if installed."""
    try:
        return ssl.create_default_context()
    except Exception:
        pass
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _download_with_urllib(url: str, partial: Path) -> None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "osagent-model-download"},
    )
    ctx = _ssl_context()
    with urllib.request.urlopen(req, timeout=120, context=ctx) as resp:  # noqa: S310
        total = int(resp.headers.get("Content-Length") or 0)
        label = partial.name.replace(".partial", "")
        print(
            f"Downloading {label}"
            + (f" ({_format_bytes(total)})" if total else "")
            + " …"
        )
        done = 0
        chunk = 1024 * 1024
        last_pct = -1
        with partial.open("wb") as out:
            while True:
                buf = resp.read(chunk)
                if not buf:
                    break
                out.write(buf)
                done += len(buf)
                if total > 0:
                    pct = int(done * 100 / total)
                    if pct != last_pct and (pct % 2 == 0 or pct == 100):
                        print(
                            f"\r  {pct:3d}%  {_format_bytes(done)} / {_format_bytes(total)}",
                            end="",
                            flush=True,
                        )
                        last_pct = pct
                else:
                    print(f"\r  {_format_bytes(done)}", end="", flush=True)
        print()
    if not partial.is_file() or partial.stat().st_size < 1000:
        raise RuntimeError("urllib download produced an empty file")


def download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_suffix(dest.suffix + ".partial")
    if partial.exists():
        partial.unlink()

    # Clock skew on live systems is the #1 cause of CERTIFICATE_VERIFY_FAILED
    _try_sync_clock()

    errors: list[str] = []
    # Prefer curl/wget — they use the distro CA store (ca-certificates)
    for name, fn in (
        ("curl", _download_with_curl),
        ("wget", _download_with_wget),
        ("urllib", _download_with_urllib),
    ):
        if name in {"curl", "wget"} and not _which(name):
            continue
        try:
            if partial.exists():
                partial.unlink()
            print(f"Fetching model via {name}…")
            fn(url, partial)
            break
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            errors.append(f"{name}: {msg}")
            if partial.exists():
                try:
                    partial.unlink()
                except OSError:
                    pass
            # On SSL failure, sync clock once more and retry curl once
            if "CERTIFICATE" in msg.upper() or "SSL" in msg.upper():
                print(
                    "  TLS certificate error — syncing clock and retrying…",
                    file=sys.stderr,
                )
                _try_sync_clock()
                if name != "curl" and _which("curl"):
                    try:
                        _download_with_curl(url, partial)
                        break
                    except Exception as exc2:  # noqa: BLE001
                        errors.append(f"curl-retry: {exc2}")
            continue
    else:
        hint = (
            "Tips: check Wi‑Fi; ensure ca-certificates is installed; "
            "fix the clock (sudo timedatectl set-ntp true)."
        )
        raise RuntimeError("Download failed:\n  - " + "\n  - ".join(errors) + f"\n{hint}")

    if dest.exists():
        dest.unlink()
    partial.rename(dest)
    print(f"Saved model to {dest} ({_format_bytes(dest.stat().st_size)})")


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


def prompt_download(local: LocalLLMConfig, *, auto_yes: bool = False) -> bool:
    name = local.model_name or Path(local.model_path).name
    print(f"Local model not found: {local.model_path}")
    print(f"Recommended model: {name}")
    if local.download_url:
        print(f"Source: {local.download_url}")
    else:
        print("No download_url configured in config.toml — cannot auto-download.")
        return False

    mem = _mem_available_mb()
    cpus = os.cpu_count() or 0
    if mem is not None and (mem < 5500 or cpus <= 2):
        print("")
        print(
            "  This machine looks low on RAM/CPU. A 4B model often times out "
            "even on “Hi” (huge system prompt)."
        )
        print(
            "  Prefer Qwen2.5-1.5B or Llama 3.2 1B — see docs/MODELS.md "
            "(or set llm.provider = \"api\")."
        )

    if auto_yes:
        return True

    if not sys.stdin.isatty():
        print("Non-interactive session; pass --download-model to fetch automatically.")
        return False

    try:
        # Default No — never download unless the user opts in
        answer = input("Download now? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in {"y", "yes"}


def ensure_local_model(
    cfg: AppConfig,
    *,
    force_download: bool = False,
    auto_yes: bool = False,
) -> bool:
    """Return True if a usable local model file exists after this call."""
    if cfg.llm.provider != "local":
        return True

    local = cfg.llm.local
    path = Path(local.model_path)

    if model_available(path) and not force_download:
        return True

    if not local.download_on_missing and not force_download:
        print(
            f"Local model missing at {path} and llm.local.download_on_missing is false.",
            file=sys.stderr,
        )
        return False

    if not local.download_url:
        print(
            f"Local model missing at {path} and no llm.local.download_url is set.",
            file=sys.stderr,
        )
        return False

    if force_download or prompt_download(local, auto_yes=auto_yes):
        try:
            download_file(local.download_url, path)
        except Exception as exc:  # noqa: BLE001
            print(f"Model download failed: {exc}", file=sys.stderr)
            return False
        return model_available(path)

    print("Model download skipped.", file=sys.stderr)
    return False
