"""
Session-only Google Drive mount ("Cloud" desktop icon).

Plug-and-play: PicoSoul’s Google OAuth *app* client is baked into the ISO/payload
(read-only). End users only sign in with Google; their tokens + VFS cache live
under /run or /tmp and are wiped on reboot/unplug. Nothing is written to USB
persistence for Cloud.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REMOTE_NAME = "cloud"
# Prefer XDG runtime (tmpfs); fall back to /tmp (also tmpfs on live).
_DIR_NAME = "picosoul-cloud"
_BUILTIN_NAME = "cloud_oauth.builtin.json"


def session_root() -> Path:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    for cand in (
        Path(f"/run/user/{uid}") / _DIR_NAME,
        Path("/tmp") / f"{_DIR_NAME}-{uid}",
        Path("/tmp") / _DIR_NAME,
    ):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".w"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return cand
        except OSError:
            continue
    return Path("/tmp") / _DIR_NAME


def config_path() -> Path:
    return session_root() / "rclone.conf"


def mount_point() -> Path:
    return session_root() / "mnt"


def cache_dir() -> Path:
    return session_root() / "vfs-cache"


def pid_file() -> Path:
    return session_root() / "mount.pid"


def log_path() -> Path:
    return session_root() / "mount.log"


def _mask_secret(value: str) -> str:
    t = (value or "").strip()
    if len(t) <= 10:
        return "••••" if t else ""
    return t[:6] + "…" + t[-4:]


def _read_oauth_json(path: Path) -> dict[str, str] | None:
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        cid = str(data.get("client_id") or "").strip()
        secret = str(data.get("client_secret") or "").strip()
        if cid and secret:
            return {"client_id": cid, "client_secret": secret}
    except (OSError, json.JSONDecodeError, TypeError):
        return None
    return None


def _builtin_oauth_paths() -> list[Path]:
    """Read-only locations shipped with the ISO/payload (never USB persistence)."""
    paths: list[Path] = []
    # Explicit env file
    env_file = (os.environ.get("PICOSOUL_GDRIVE_OAUTH_FILE") or "").strip()
    if env_file:
        paths.append(Path(env_file))
    # Next to this module (if someone ships a sidecar json)
    paths.append(Path(__file__).resolve().parent / _BUILTIN_NAME)
    # Payload / project config (baked at build time)
    try:
        from osagent.paths import project_root

        root = project_root()
        paths.append(root / "config" / _BUILTIN_NAME)
    except Exception:
        pass
    payload = Path(
        os.environ.get("PICOSOUL_PAYLOAD_MOUNT") or "/run/picosoul/payload"
    )
    paths.append(payload / "opt" / "picosoul" / "config" / _BUILTIN_NAME)
    # Dedupe
    seen: set[str] = set()
    out: list[Path] = []
    for p in paths:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def load_oauth_client() -> dict[str, str]:
    """
    Google OAuth Desktop client for PicoSoul Cloud (app credentials).

    Order: env vars → baked-in payload/config JSON.
    Never reads/writes USB persistence. Does not use rclone’s shared client.
    """
    cid = (os.environ.get("PICOSOUL_GDRIVE_CLIENT_ID") or "").strip()
    secret = (os.environ.get("PICOSOUL_GDRIVE_CLIENT_SECRET") or "").strip()
    if cid and secret:
        return {"client_id": cid, "client_secret": secret}
    for path in _builtin_oauth_paths():
        hit = _read_oauth_json(path)
        if hit:
            return hit
    return {"client_id": "", "client_secret": ""}


def oauth_configured() -> bool:
    c = load_oauth_client()
    return bool(c.get("client_id") and c.get("client_secret"))


def oauth_source() -> str:
    """Where app credentials came from (for status UI)."""
    cid = (os.environ.get("PICOSOUL_GDRIVE_CLIENT_ID") or "").strip()
    secret = (os.environ.get("PICOSOUL_GDRIVE_CLIENT_SECRET") or "").strip()
    if cid and secret:
        return "env"
    for path in _builtin_oauth_paths():
        if _read_oauth_json(path):
            return str(path)
    return ""


def set_oauth_client(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Cloud OAuth is plug-and-play via baked-in credentials — not saved to USB.

    This endpoint only reports status (ignores writes) so Settings cannot
    leave secrets on persistence.
    """
    _ = payload  # intentionally unused — no USB writes
    snap = oauth_snapshot()
    if snap.get("ready"):
        return {
            "ok": True,
            "message": (
                "Cloud OAuth is baked into this PicoSoul build (read-only). "
                "No USB save needed — open the Cloud icon and sign in with Google."
            ),
            **snap,
        }
    return {
        "ok": False,
        "message": (
            "This build has no baked-in Google OAuth client. "
            "CI: set Actions secrets PICOSOUL_GDRIVE_CLIENT_ID and "
            "PICOSOUL_GDRIVE_CLIENT_SECRET, then rebuild. "
            "Local: add gitignored config/cloud_oauth.builtin.json. "
            "End users never store this on USB."
        ),
        **snap,
    }


def oauth_snapshot(*, reveal_secrets: bool = False) -> dict[str, Any]:
    c = load_oauth_client()
    ready = bool(c.get("client_id") and c.get("client_secret"))
    src = oauth_source()
    return {
        "client_id": (
            c["client_id"]
            if reveal_secrets
            else _mask_secret(c.get("client_id") or "")
        ),
        "client_secret": (
            c["client_secret"]
            if reveal_secrets
            else ("••••" if c.get("client_secret") else "")
        ),
        "client_id_set": bool(c.get("client_id")),
        "client_secret_set": bool(c.get("client_secret")),
        "ready": ready,
        "source": src,
        "path": src if src and src != "env" else "",
        "hint": (
            "Plug-and-play: PicoSoul ships its own Google OAuth Desktop client "
            "in the ISO (not on USB). Users only Google-sign-in each session; "
            "tokens stay in RAM and vanish on reboot. "
            "Builders: inject PICOSOUL_GDRIVE_CLIENT_ID/SECRET at payload "
            "build (GitHub Actions secrets), or a local gitignored "
            "config/cloud_oauth.builtin.json. Never commit secrets."
        ),
    }


def find_rclone() -> str | None:
    return shutil.which("rclone")


def is_mounted() -> bool:
    mnt = mount_point()
    if not mnt.is_dir():
        return False
    try:
        # Prefer findmnt when available
        if shutil.which("findmnt"):
            r = subprocess.run(
                ["findmnt", "-n", "-T", str(mnt)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if r.returncode == 0 and (r.stdout or "").strip():
                return True
        # Fallback: mount table
        mounts = Path("/proc/mounts")
        if mounts.is_file():
            blob = mounts.read_text(encoding="utf-8", errors="replace")
            target = str(mnt.resolve())
            for line in blob.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] == target:
                    return True
                if len(parts) >= 2 and parts[1] == str(mnt):
                    return True
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["RCLONE_CONFIG"] = str(config_path())
    # Never use keyring / home config
    env.pop("RCLONE_CONFIG_PASS", None)
    return env


def ensure_rclone(*, interactive: bool = True) -> str | None:
    hit = find_rclone()
    if hit:
        return hit
    print("  rclone not found — installing (apt)…", flush=True)
    if not shutil.which("apt-get"):
        print("  apt-get missing; install rclone manually.", flush=True)
        return None
    prefix: list[str] = []
    if hasattr(os, "geteuid") and os.geteuid() != 0 and shutil.which("sudo"):
        prefix = ["sudo", "-n"]
    for pkgs in (("rclone", "fuse3"), ("rclone",)):
        cmd = [*prefix, "apt-get", "install", "-y", "--no-install-recommends", *pkgs]
        try:
            r = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
                env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"  apt install failed: {exc}", flush=True)
            continue
        hit = find_rclone()
        if hit:
            return hit
        if r.returncode != 0:
            err = ((r.stderr or "") + (r.stdout or "")).strip()[:300]
            print(f"  apt: {err}", flush=True)
    if interactive:
        print("  Could not install rclone. Connect network and try again.", flush=True)
    return None


def _remote_configured() -> bool:
    conf = config_path()
    if not conf.is_file():
        return False
    try:
        text = conf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if f"[{REMOTE_NAME}]" not in text:
        return False
    normalized = text.replace(" ", "").lower()
    return "type=drive" in normalized


def _write_remote_stub() -> None:
    conf = config_path()
    conf.parent.mkdir(parents=True, exist_ok=True)
    oauth = load_oauth_client()
    cid = (oauth.get("client_id") or "").replace("\n", "").strip()
    secret = (oauth.get("client_secret") or "").replace("\n", "").strip()
    lines = [
        "# PicoSoul Cloud — user token is session-only (deleted on reboot)",
        f"[{REMOTE_NAME}]",
        "type = drive",
        "scope = drive",
        "config_is_local = true",
    ]
    if cid and secret:
        lines.append(f"client_id = {cid}")
        lines.append(f"client_secret = {secret}")
    conf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        conf.chmod(0o600)
    except OSError:
        pass


def is_signed_in() -> bool:
    conf = config_path()
    if not conf.is_file():
        return False
    try:
        text = conf.read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return False
    return "token" in text and "{" in text


def authorize(*, force: bool = False) -> bool:
    """Open Google login in the browser and store token in session rclone.conf."""
    rclone = ensure_rclone()
    if not rclone:
        return False
    if is_signed_in() and not force:
        return True

    if not oauth_configured():
        print("", flush=True)
        print("  This PicoSoul build has no baked-in Google OAuth client.", flush=True)
        print(
            "  (rclone’s shared app is rate-limited — we never use it.)",
            flush=True,
        )
        print("", flush=True)
        print("  Builder (once, not on the USB):", flush=True)
        print("    1) Google Cloud → enable Drive API", flush=True)
        print("    2) Create OAuth client ID (Desktop app)", flush=True)
        print("    3) Add GitHub Actions secrets (or local gitignored json)", flush=True)
        print("    4) Rebuild payload/ISO", flush=True)
        print("", flush=True)
        print(
            "  End users: plug in → open Cloud → Google sign-in. "
            "Nothing stored on USB.",
            flush=True,
        )
        print("", flush=True)
        return False

    if not _remote_configured() or force:
        _write_remote_stub()

    print("", flush=True)
    print("  Cloud — Google Drive (this session only)", flush=True)
    print("  Using your Google OAuth client (not rclone’s shared app).", flush=True)
    print("  A browser window will open for Google sign-in.", flush=True)
    print("  User access is wiped on reboot / unplug.", flush=True)
    print("", flush=True)

    # reconnect opens local auth flow when config_is_local
    cmd = [
        rclone,
        "config",
        "reconnect",
        f"{REMOTE_NAME}:",
        "--config",
        str(config_path()),
    ]
    # Newer rclone: skip prompts when possible
    try:
        r = subprocess.run(
            [*cmd, "--auto-confirm"],
            env=_env(),
            timeout=600,
            check=False,
        )
        if r.returncode != 0:
            r = subprocess.run(cmd, env=_env(), timeout=600, check=False)
    except subprocess.TimeoutExpired:
        print("  Google login timed out.", flush=True)
        return False
    except OSError as exc:
        print(f"  rclone auth failed: {exc}", flush=True)
        return False

    if r.returncode != 0 or not is_signed_in():
        # Fallback: config create (may prompt)
        print("  Trying alternate Google login…", flush=True)
        try:
            conf = config_path()
            if conf.is_file():
                conf.unlink()
        except OSError:
            pass
        oauth = load_oauth_client()
        create_cmd = [
            rclone,
            "config",
            "create",
            REMOTE_NAME,
            "drive",
            "scope",
            "drive",
            "config_is_local",
            "true",
            "client_id",
            oauth["client_id"],
            "client_secret",
            oauth["client_secret"],
            "--config",
            str(config_path()),
            "--non-interactive",
        ]
        create = subprocess.run(
            create_cmd,
            env=_env(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        # non-interactive create often needs reconnect for token
        if not is_signed_in():
            subprocess.run(
                [
                    rclone,
                    "config",
                    "reconnect",
                    f"{REMOTE_NAME}:",
                    "--config",
                    str(config_path()),
                ],
                env=_env(),
                timeout=600,
                check=False,
            )
        if create.returncode != 0 and not is_signed_in():
            detail = (create.stderr or create.stdout or "").strip()[:400]
            if detail:
                print(f"  {detail}", flush=True)

    if not is_signed_in():
        print("  Google sign-in did not complete.", flush=True)
        return False
    print("  Signed in.", flush=True)
    return True


def _kill_old_mount() -> None:
    pf = pid_file()
    if pf.is_file():
        try:
            pid = int(pf.read_text(encoding="utf-8").strip())
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.5)
        except (OSError, ValueError):
            pass
        try:
            pf.unlink(missing_ok=True)
        except OSError:
            pass
    mnt = mount_point()
    if shutil.which("fusermount3"):
        subprocess.run(
            ["fusermount3", "-u", str(mnt)],
            capture_output=True,
            timeout=15,
            check=False,
        )
    elif shutil.which("fusermount"):
        subprocess.run(
            ["fusermount", "-u", str(mnt)],
            capture_output=True,
            timeout=15,
            check=False,
        )
    elif shutil.which("umount"):
        subprocess.run(
            ["umount", str(mnt)],
            capture_output=True,
            timeout=15,
            check=False,
        )


def mount() -> bool:
    rclone = ensure_rclone()
    if not rclone:
        return False
    if not is_signed_in():
        print("  Not signed in.", flush=True)
        return False
    if is_mounted():
        return True

    mnt = mount_point()
    cache = cache_dir()
    mnt.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    _kill_old_mount()

    log = log_path()
    cmd = [
        rclone,
        "mount",
        f"{REMOTE_NAME}:",
        str(mnt),
        "--config",
        str(config_path()),
        "--vfs-cache-mode",
        "writes",
        "--cache-dir",
        str(cache),
        "--dir-cache-time",
        "30s",
        "--poll-interval",
        "1m",
        "--attr-timeout",
        "10s",
        "--umask",
        "002",
        "--daemon",
        "--log-file",
        str(log),
        "--log-level",
        "INFO",
    ]
    print(f"  Mounting Google Drive → {mnt} …", flush=True)
    try:
        r = subprocess.run(cmd, env=_env(), timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"  Mount failed: {exc}", flush=True)
        return False
    if r.returncode != 0:
        # Some rclone builds need foreground + background ourselves
        print("  Daemon mount failed — trying background mount…", flush=True)
        try:
            log_fp = open(log, "a", encoding="utf-8", errors="replace")
            proc = subprocess.Popen(
                [c for c in cmd if c != "--daemon"],
                env=_env(),
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            pid_file().write_text(str(proc.pid), encoding="utf-8")
        except OSError as exc:
            print(f"  Mount failed: {exc}", flush=True)
            return False

    for _ in range(40):
        if is_mounted():
            print(f"  Cloud ready: {mnt}", flush=True)
            return True
        time.sleep(0.25)
    print("  Mount did not become ready. See:", log, flush=True)
    try:
        if log.is_file():
            print(log.read_text(encoding="utf-8", errors="replace")[-800:], flush=True)
    except OSError:
        pass
    return False


def open_folder() -> bool:
    mnt = mount_point()
    if not mnt.is_dir():
        return False
    for cmd in (
        ["pcmanfm", str(mnt)],
        ["xdg-open", str(mnt)],
        ["thunar", str(mnt)],
    ):
        if not shutil.which(cmd[0]):
            continue
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError:
            continue
    print(f"  Open folder manually: {mnt}", flush=True)
    return False


def logout(*, wipe: bool = True) -> bool:
    """Unmount and delete session credentials / cache."""
    print("  Signing out of Cloud…", flush=True)
    _kill_old_mount()
    root = session_root()
    if wipe:
        for path in (config_path(), pid_file(), log_path()):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        cache = cache_dir()
        if cache.is_dir():
            shutil.rmtree(cache, ignore_errors=True)
        # Leave empty mnt dir; remove contents if any local debris
        mnt = mount_point()
        if mnt.is_dir() and not is_mounted():
            try:
                for child in mnt.iterdir():
                    if child.is_file():
                        child.unlink(missing_ok=True)
                    elif child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
            except OSError:
                pass
    print(f"  Signed out. Session dir: {root} (cleared).", flush=True)
    return True


def connect_and_open(*, force_login: bool = False) -> int:
    """Main desktop entry: authorize if needed, mount, open file manager."""
    print("", flush=True)
    print("  ══════════════════════════════════════", flush=True)
    print("  Cloud — Google Drive (session only)", flush=True)
    print("  ══════════════════════════════════════", flush=True)
    print("  Edits sync to Drive while online.", flush=True)
    print("  Unplug USB or reboot → local access is gone.", flush=True)
    print("", flush=True)

    if is_mounted() and not force_login:
        print("  Already connected.", flush=True)
        open_folder()
        return 0

    if not ensure_rclone():
        return 1
    if not authorize(force=force_login):
        return 1
    if not mount():
        return 1
    open_folder()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    cmd = (args[0] if args else "open").strip().lower()
    if cmd in {"-h", "--help", "help"}:
        print(
            "Usage: picosoul-cloud [open|login|logout|status]\n"
            "  open    Sign in if needed, mount Drive, open folder (default)\n"
            "  login   Force Google sign-in again, then mount\n"
            "  logout  Unmount and wipe session tokens/cache\n"
            "  status  Show mount / config paths"
        )
        return 0
    if cmd in {"logout", "signout", "sign-out", "disconnect"}:
        return 0 if logout() else 1
    if cmd in {"status"}:
        print(f"session:  {session_root()}")
        print(f"config:   {config_path()} ({'yes' if config_path().is_file() else 'no'})")
        print(f"token:    {'yes' if is_signed_in() else 'no'}")
        print(f"mounted:  {'yes' if is_mounted() else 'no'}")
        print(f"mount:    {mount_point()}")
        print(f"rclone:   {find_rclone() or 'missing'}")
        return 0
    if cmd in {"login", "signin", "sign-in", "reauth"}:
        return connect_and_open(force_login=True)
    # open / connect / default
    return connect_and_open(force_login=False)


if __name__ == "__main__":
    raise SystemExit(main())
