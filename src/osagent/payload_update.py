"""Optional check/replace for PicoSoul squashfs payload on persistence.

After download, remounts the squashfs live so a full OS reboot is not required.
The running Python process still holds old code in memory until the agent is
restarted (re-exec or close/reopen the PicoSoul terminal).
"""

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
STAMP = PAYLOAD_DIR / ".mounted-sha256"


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
            capture=False,
        )
    elif which("wget"):
        code, _, err = run_cmd(
            ["wget", "-O", str(partial), url],
            timeout=timeout,
            capture=False,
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


def _sudo_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


def remount_payload(*, squashfs: Path | None = None) -> bool:
    """
    Unmount + remount the agent squashfs so new processes see new code.
    Prefer /usr/local/bin/picosoul-reload-payload when present (ISO helper).
    """
    helper = which("picosoul-reload-payload")
    if helper:
        code, out, err = run_cmd([helper], timeout=120, capture=False)
        return code == 0

    src = squashfs or (PAYLOAD_DIR / PAYLOAD_NAME)
    if not src.is_file():
        print(f"  No payload file at {src}")
        return False
    prefix = _sudo_prefix()
    run_cmd(["sync"], timeout=60)
    MOUNT.mkdir(parents=True, exist_ok=True)
    # Clean umount, then lazy if busy (running agent holds FDs)
    code, _, _ = run_cmd([*prefix, "umount", str(MOUNT)], timeout=30)
    if code != 0:
        run_cmd([*prefix, "umount", "-l", str(MOUNT)], timeout=30)
    code, out, err = run_cmd(
        [*prefix, "mount", "-t", "squashfs", "-o", "loop,ro", str(src), str(MOUNT)],
        timeout=60,
    )
    if code != 0:
        print(f"  Remount failed: {(err or out)[:400]}")
        return False
    # Stamp for bootstrap hot-reload detection
    code, out, _ = run_cmd(["sha256sum", str(src)], timeout=120)
    if code == 0 and out:
        try:
            STAMP.parent.mkdir(parents=True, exist_ok=True)
            STAMP.write_text(out.split()[0] + "\n", encoding="utf-8")
        except OSError:
            pass
    ver = ""
    try:
        ver = (MOUNT / "opt" / "picosoul" / "VERSION").read_text(
            encoding="utf-8"
        ).strip()
    except OSError:
        ver = "unknown"
    print(f"  Remounted payload at {MOUNT} (version {ver})")
    return True


def reexec_agent(argv: list[str] | None = None) -> None:
    """Replace this process with a fresh picosoul-agent (loads remounted code)."""
    launcher = which("picosoul-agent") or "/usr/local/bin/picosoul-agent"
    args = list(argv) if argv is not None else []
    # Drop one-shot update flags so we don't loop
    skip = {"--reload-payload", "--update-payload"}
    cleaned = [a for a in args if a not in skip]
    print("  Restarting agent with new payload (no OS reboot)…")
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execv(launcher, [launcher, *cleaned])
    except OSError as exc:
        print(f"  Could not re-exec {launcher}: {exc}")
        print("  Close this terminal and open PicoSoul again.")


def offer_payload_update(*, reexec: bool = True) -> bool:
    """
    Prompt to check GitHub for a newer squashfs; replace persistent copy,
    remount live, optionally re-exec the agent. Returns True if updated.
    """
    if not sys.stdin.isatty():
        return False
    if os.name == "nt":
        return False
    local = _local_manifest()
    local_ver = str((local or {}).get("version") or "unknown")
    print("")
    print("━━ Payload update ━━")
    print(f"  Local payload version: {local_ver}")
    if not _ask_yn("Check for PicoSoul payload update?"):
        return False

    base = _base_url()
    remote_raw = _fetch_text(f"{base}/picosoul-payload.manifest.json")
    if not remote_raw:
        print("  Could not fetch remote manifest (offline or release missing).")
        return False
    try:
        remote = json.loads(remote_raw)
    except json.JSONDecodeError:
        print("  Remote manifest is invalid JSON.")
        return False
    if not isinstance(remote, dict):
        print("  Remote manifest has unexpected shape.")
        return False
    remote_ver = str(remote.get("version") or "")
    if not remote_ver:
        print("  Remote manifest missing version.")
        return False
    print(f"  Remote payload version: {remote_ver}")
    if remote_ver == local_ver:
        print("  Already up to date.")
        return False
    if not _ask_yn(
        f"Download and install {remote_ver}? "
        "(remount + restart agent — no full reboot)"
    ):
        return False

    sha_text = _fetch_text(f"{base}/{PAYLOAD_NAME}.sha256")
    if not sha_text:
        print("  Could not fetch SHA256 checksum.")
        return False

    dest = PAYLOAD_DIR / PAYLOAD_NAME
    new_path = PAYLOAD_DIR / f"{PAYLOAD_NAME}.new"
    print(f"  Downloading to {new_path} …")
    if not _download_file(f"{base}/{PAYLOAD_NAME}", new_path):
        return False
    if not _verify_sha256(new_path, sha_text):
        print("  SHA256 mismatch — leaving current payload unchanged.")
        try:
            new_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False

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
        return False

    print(f"  Updated persistent payload → {remote_ver}")
    print("  Syncing disks…")
    run_cmd(["sync"], timeout=120)
    run_cmd([*_sudo_prefix(), "sync"], timeout=120)

    print("  Remounting new payload (no OS reboot)…")
    if not remount_payload(squashfs=dest):
        print("  Remount failed — file is updated; run: picosoul-reload-payload")
        print("  Then close and reopen the PicoSoul terminal.")
        return True

    print("  New code is on disk and remounted.")
    print("  This running process still has the old modules in memory.")
    if reexec and _ask_yn("Restart agent now to load the new code?"):
        # Preserve argv after script name
        reexec_agent(sys.argv[1:])
    else:
        print("  Close this terminal and open PicoSoul again (reboot not needed).")
    return True
