"""Optional check/replace for PicoSoul squashfs payload on persistence."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from osagent.tools.linux_exec import run_cmd, which

DEFAULT_BASE_URL = (
    "https://github.com/h-viseria/picosoul/releases/download/iso-latest"
)
PAYLOAD_NAME = "picosoul-payload.squashfs"
PAYLOAD_DIR = Path("/var/lib/picosoul/payload")
MOUNT = Path(os.environ.get("PICOSOUL_PAYLOAD_MOUNT", "/run/picosoul/payload"))


def _ask_yn(prompt: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(f"{prompt} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in {"y", "yes"}


def _base_url() -> str:
    return (
        os.environ.get("PICOSOUL_PAYLOAD_URL", "").strip()
        or DEFAULT_BASE_URL
    ).rstrip("/")


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _local_manifest() -> dict[str, Any] | None:
    candidates = [
        MOUNT / "opt" / "picosoul" / "manifest.json",
        PAYLOAD_DIR / "picosoul-payload.manifest.json",
    ]
    for path in candidates:
        data = _read_json(path)
        if data:
            return data
    version_file = MOUNT / "opt" / "picosoul" / "VERSION"
    try:
        if version_file.is_file():
            return {"version": version_file.read_text(encoding="utf-8").strip()}
    except OSError:
        pass
    return None


def _fetch_text(url: str, timeout: int = 60) -> str | None:
    if which("curl"):
        code, out, err = run_cmd(["curl", "-fsSL", url], timeout=timeout)
        if code == 0 and out:
            return out
    if which("wget"):
        code, out, err = run_cmd(["wget", "-qO-", url], timeout=timeout)
        if code == 0 and out:
            return out
    return None


def _download_file(url: str, dest: Path, timeout: int = 600) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_suffix(dest.suffix + ".partial")
    if which("curl"):
        code, _, err = run_cmd(
            ["curl", "-fL", "--retry", "3", "-o", str(partial), url],
            timeout=timeout,
        )
    elif which("wget"):
        code, _, err = run_cmd(
            ["wget", "-O", str(partial), url],
            timeout=timeout,
        )
    else:
        print("  Need curl or wget to download payload updates.")
        return False
    if code != 0 or not partial.is_file() or partial.stat().st_size < 1000:
        print(f"  Download failed: {(err or '')[:400]}")
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    partial.replace(dest)
    return True


def _verify_sha256(file_path: Path, sum_text: str) -> bool:
    expect = (sum_text or "").split()[0].strip()
    if not expect or len(expect) < 32:
        return False
    code, out, _ = run_cmd(["sha256sum", str(file_path)], timeout=120)
    if code != 0 or not out:
        return False
    got = out.split()[0].strip()
    return got == expect


def offer_payload_update() -> None:
    """Prompt to check GitHub for a newer squashfs; replace persistent copy."""
    if not sys.stdin.isatty():
        return
    if os.name == "nt":
        return
    local = _local_manifest()
    local_ver = str((local or {}).get("version") or "unknown")
    print("")
    print("━━ Payload update ━━")
    print(f"  Local payload version: {local_ver}")
    if not _ask_yn("Check for PicoSoul payload update?"):
        return

    base = _base_url()
    remote_raw = _fetch_text(f"{base}/picosoul-payload.manifest.json")
    if not remote_raw:
        print("  Could not fetch remote manifest (offline or release missing).")
        return
    try:
        remote = json.loads(remote_raw)
    except json.JSONDecodeError:
        print("  Remote manifest is invalid JSON.")
        return
    if not isinstance(remote, dict):
        print("  Remote manifest has unexpected shape.")
        return
    remote_ver = str(remote.get("version") or "")
    if not remote_ver:
        print("  Remote manifest missing version.")
        return
    print(f"  Remote payload version: {remote_ver}")
    if remote_ver == local_ver:
        print("  Already up to date.")
        return
    if not _ask_yn(f"Download and install {remote_ver}? (applies after reboot)"):
        return

    sha_text = _fetch_text(f"{base}/{PAYLOAD_NAME}.sha256")
    if not sha_text:
        print("  Could not fetch SHA256 checksum.")
        return

    dest = PAYLOAD_DIR / PAYLOAD_NAME
    new_path = PAYLOAD_DIR / f"{PAYLOAD_NAME}.new"
    print(f"  Downloading to {new_path} …")
    if not _download_file(f"{base}/{PAYLOAD_NAME}", new_path):
        return
    if not _verify_sha256(new_path, sha_text):
        print("  SHA256 mismatch — leaving current payload unchanged.")
        try:
            new_path.unlink(missing_ok=True)
        except OSError:
            pass
        return

    # Atomic replace of persistent copy (do not remount live)
    try:
        PAYLOAD_DIR.mkdir(parents=True, exist_ok=True)
        new_path.replace(dest)
        (PAYLOAD_DIR / f"{PAYLOAD_NAME}.sha256").write_text(
            sha_text if sha_text.endswith("\n") else sha_text + "\n",
            encoding="utf-8",
        )
        (PAYLOAD_DIR / "picosoul-payload.manifest.json").write_text(
            json.dumps(remote, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"  Could not replace payload: {exc}")
        print("  Tip: need writable persistence (sudo picosoul-make-persistence).")
        return

    print(f"  Updated persistent payload → {remote_ver}")
    # Flush USB persistence before reboot — unclean reboot aborts the ext4 journal
    # and remounts read-only (EXT4-fs error on next boot).
    print("  Syncing disks…")
    run_cmd(["sync"], timeout=120)
    run_cmd(["sudo", "sync"], timeout=120)
    print("  Reboot to use it: sudo reboot")
    if _ask_yn("Reboot now?"):
        run_cmd(["sudo", "sync"], timeout=120)
        run_cmd(["sudo", "reboot"], timeout=30)
