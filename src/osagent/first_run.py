"""Deterministic first-run / remove-apps setup (no LLM).

Install: browser / LibreOffice / PDF / VLC / photo (eog) via portable or apt.
Remove: same apps via ``picosoul-agent --remove-apps`` / ``picosoul-remove-apps``.

Browser: choose Firefox (portable / apt) or Brave (official apt).
Other apps: portable USB bundle, then apt.

Every successful install gets ~/Desktop + applications-menu icons.

Default answer is No / skip. State is saved so we do not re-ask
completed/skipped items unless --first-run is passed.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from osagent.config import FirstRunConfig
from osagent.paths import config_dir, project_root
from osagent.platform_info import HostOS
from osagent.tools.linux_exec import package_manager, root_prefix, run_cmd, which


STATE_NAME = "first_run.json"


@dataclass
class BundleOffer:
    id: str
    title: str
    check_bins: tuple[str, ...]
    apt_packages: tuple[str, ...]
    # Relative name for ~/.local/bin symlink
    link_name: str
    # Filename patterns under portable roots (case-insensitive match on name)
    portable_name_contains: tuple[str, ...] = ()
    # Prefer these suffixes when scanning
    portable_suffixes: tuple[str, ...] = (".appimage",)


BUNDLES: tuple[BundleOffer, ...] = (
    BundleOffer(
        id="browser",
        title="Web browser",
        check_bins=(
            "picosurf",
            "firefox",
            "firefox-esr",
            "brave-browser",
            "brave",
        ),
        apt_packages=("firefox-esr",),  # Brave / PicoSurf use separate installers
        link_name="firefox",
        portable_name_contains=("firefox", "brave", "picosurf"),
        portable_suffixes=(".appimage",),
    ),
    BundleOffer(
        id="office",
        title="LibreOffice (Writer / Calc / Impress)",
        check_bins=("libreoffice", "soffice"),
        apt_packages=(
            "libreoffice-writer",
            "libreoffice-calc",
            "libreoffice-impress",
            "libreoffice-gtk3",
        ),
        link_name="libreoffice",
        portable_name_contains=("libreoffice",),
        portable_suffixes=(".appimage",),
    ),
    BundleOffer(
        id="pdf",
        title="PDF viewer (Evince)",
        check_bins=("evince",),
        apt_packages=("evince",),
        link_name="evince",
        portable_name_contains=(),
        portable_suffixes=(),
    ),
    BundleOffer(
        id="media",
        title="VLC media player (sound & video)",
        check_bins=("vlc",),
        apt_packages=("vlc",),
        link_name="vlc",
        portable_name_contains=("vlc",),
        portable_suffixes=(".appimage",),
    ),
    BundleOffer(
        id="photo",
        title="Photo viewer (Eye of GNOME)",
        check_bins=("eog",),
        apt_packages=("eog",),
        link_name="eog",
        portable_name_contains=(),
        portable_suffixes=(),
    ),
)


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".picosoul_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _persistence_active() -> bool:
    """True when live-boot mounted a persistence volume."""
    for p in ("/run/live/persistence", "/lib/live/mount/persistence"):
        path = Path(p)
        try:
            if path.is_dir() and any(path.iterdir()):
                return True
        except OSError:
            continue
    try:
        if Path("/var/lib/picosoul/.persistence_ok").is_file():
            return True
    except OSError:
        pass
    return False


def _persistence_on_cmdline() -> bool:
    try:
        return "persistence" in Path("/proc/cmdline").read_text(encoding="utf-8")
    except OSError:
        return False


def _persistence_volume_exists() -> tuple[bool, str]:
    """
    True when a persistence partition/image already exists on disk,
    even if this boot did not mount it (GRUB: plain PicoSoul).
    Returns (exists, hint).
    """
    code, out, _ = run_cmd(["blkid", "-L", "persistence"], timeout=15)
    if code == 0 and out.strip().startswith("/dev/"):
        return True, out.strip()

    code, out, _ = run_cmd(
        ["lsblk", "-lnpo", "NAME,SIZE,LABEL"],
        timeout=15,
    )
    if code == 0 and out:
        for ln in out.splitlines():
            parts = ln.split(None, 2)
            if len(parts) < 3:
                continue
            if parts[2].strip().lower() != "persistence":
                continue
            size = parts[1]
            if size.endswith("M"):
                try:
                    if float(size[:-1]) < 256:
                        continue
                except ValueError:
                    pass
            return True, parts[0]

    # Ventoy file-backed persistence (not loop-mounted on non-persistence boot)
    search_roots = [
        Path("/media"),
        Path("/mnt"),
        Path("/run/media"),
    ]
    for root in search_roots:
        if not root.is_dir():
            continue
        try:
            for img in root.rglob("picosoul-persistence.img"):
                try:
                    if img.is_file() and img.stat().st_size >= 256 * 1024 * 1024:
                        return True, str(img)
                except OSError:
                    continue
        except OSError:
            continue
    return False, ""


def _list_usb_disks() -> list[dict[str, str]]:
    """Candidate whole disks for persistence (prefer USB/removable)."""
    code, out, _ = run_cmd(
        ["lsblk", "-dnpo", "NAME,SIZE,TYPE,TRAN,RM,MODEL"],
        timeout=15,
    )
    if code != 0 or not out:
        return []
    disks: list[dict[str, str]] = []
    for ln in out.splitlines():
        parts = ln.split(None, 5)
        if len(parts) < 3:
            continue
        name, size, typ = parts[0], parts[1], parts[2]
        tran = parts[3] if len(parts) > 3 else ""
        rm = parts[4] if len(parts) > 4 else "0"
        model = parts[5] if len(parts) > 5 else ""
        if typ != "disk":
            continue
        if tran in {"nvme", "sata"} and rm not in {"1", "true"}:
            continue
        disks.append(
            {
                "name": name,
                "size": size,
                "tran": tran or "?",
                "model": model.strip() or "disk",
            }
        )
    disks.sort(key=lambda d: (0 if d["tran"] == "usb" else 1, d["name"]))
    return disks


def offer_persistence_setup() -> bool:
    """Public entry: offer persistence before Wi‑Fi/apps. True if stopping (reboot)."""
    if not sys.stdin.isatty():
        return False
    return _offer_make_persistence()


def _disk_looks_ventoy(disk: str) -> bool:
    code, out, _ = run_cmd(["lsblk", "-lnpo", "LABEL", disk], timeout=10)
    if code != 0 or not out:
        return False
    return any(ln.strip().lower() == "ventoy" for ln in out.splitlines())


def _run_persistence_helper(helper: str, disk: str) -> int:
    """Run make-persistence with a live terminal (sudo password + progress)."""
    import subprocess

    print(f"  Running: sudo {helper} {disk}", flush=True)
    print("  (live output follows — creating a Ventoy image can take a few minutes)", flush=True)
    try:
        completed = subprocess.run(
            ["sudo", helper, disk],
            timeout=900,
            check=False,
        )
        return int(completed.returncode)
    except FileNotFoundError:
        print("  sudo or helper missing.", flush=True)
        return 127
    except subprocess.TimeoutExpired:
        print("  Timed out creating persistence.", flush=True)
        return 124


def _offer_make_persistence() -> bool:
    """Ask to create persistence + optional reboot. Returns True if created/stopping."""
    if _persistence_active():
        return False

    # Persistence already on the stick, but this boot skipped it (plain PicoSoul).
    exists, where = _persistence_volume_exists()
    if exists:
        print("", flush=True)
        print("━━ USB persistence ━━", flush=True)
        print(f"  Persistence already exists ({where}).", flush=True)
        if not _persistence_on_cmdline():
            print(
                "  This boot is without persistence — settings will not be saved.",
                flush=True,
            )
            print(
                "  Reboot and choose GRUB:  PicoSoul (persistence)",
                flush=True,
            )
            if _ask_yn("Reboot now into persistence?"):
                print("  Syncing disks…", flush=True)
                run_cmd(["sync"], timeout=120)
                run_cmd(["sudo", "sync"], timeout=120)
                print(
                    "  Rebooting… At GRUB choose: PicoSoul (persistence)",
                    flush=True,
                )
                run_cmd(["sudo", "reboot"], timeout=30)
                return True
            print(
                "  OK — continuing without persistence for this session only.",
                flush=True,
            )
        return False

    helper = which("picosoul-make-persistence")
    if not helper:
        return False

    print("", flush=True)
    print("━━ USB persistence ━━", flush=True)
    print(
        "Without it, Wi‑Fi, Firefox, and first-run answers reset every reboot.",
        flush=True,
    )
    print(
        "File Manager ~1–2 GB is normal until persistence exists.",
        flush=True,
    )

    disks = _list_usb_disks()
    ventoy_disks = [d for d in disks if _disk_looks_ventoy(d["name"])]
    if ventoy_disks:
        print("", flush=True)
        print(
            "  Ventoy detected. While booted from this stick the data volume",
            flush=True,
        )
        print(
            "  usually cannot be mounted (busy / VentoyPart) — live setup often fails.",
            flush=True,
        )
        print("  Do this on Windows instead (USB plugged into your PC):", flush=True)
        print(
            "    .\\scripts\\distro\\setup_ventoy_persistence.ps1",
            flush=True,
        )
        print("  Or reinstall Ventoy with 8 GB reserved space, then re-run here.", flush=True)
        print(
            "  Trying live setup anyway only works if free partition space exists.",
            flush=True,
        )
        if not _ask_yn("Try live persistence setup anyway?"):
            print("  OK — use the Windows script, then reboot into PicoSoul (persistence).")
            return False
    else:
        if not _ask_yn("Create persistence on this USB now? (needs reboot)"):
            print("  OK — later: sudo picosoul-make-persistence /dev/sdX && sudo reboot")
            return False

    # disks already fetched above for Ventoy detect
    disk = ""
    if not disks:
        print("  Could not auto-detect a USB disk. Showing lsblk:")
        code, out, _ = run_cmd(
            ["lsblk", "-o", "NAME,SIZE,TYPE,TRAN,RM,LABEL,MOUNTPOINT"],
            timeout=15,
        )
        if out:
            print(out)
        if not sys.stdin.isatty():
            return False
        try:
            raw = input("  Enter whole-disk path (e.g. /dev/sdb), empty to cancel: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        disk = raw
    elif len(disks) == 1:
        d0 = disks[0]
        print(f"  Detected: {d0['name']}  {d0['size']}  {d0['tran']}  {d0['model']}")
        if _disk_looks_ventoy(d0["name"]):
            print(
                "  Ventoy layout: will use reserved free partition space if present,"
            )
            print("  otherwise a persistence image (needs Windows if mount fails).")
        if not _ask_yn(f"  Use {d0['name']} for persistence?"):
            return False
        disk = d0["name"]
    else:
        print("  Removable / USB disks:")
        for i, d in enumerate(disks, 1):
            tag = "  [Ventoy]" if _disk_looks_ventoy(d["name"]) else ""
            print(
                f"   {i}  {d['name']:<12}  {d['size']:<8}  {d['tran']:<5}  {d['model']}{tag}"
            )
        if not sys.stdin.isatty():
            return False
        try:
            choice = input("  Enter number (or /dev/sdX), empty to cancel: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        if not choice:
            return False
        if choice.isdigit() and 1 <= int(choice) <= len(disks):
            disk = disks[int(choice) - 1]["name"]
        else:
            disk = choice

    base = disk.rsplit("/", 1)[-1]
    is_partition = bool(
        re.match(r"^sd[a-z]+\d+$", base)
        or re.match(r"^nvme\d+n\d+p\d+$", base)
        or re.match(r"^mmcblk\d+p\d+$", base)
        or re.match(r"^vd[a-z]+\d+$", base)
    )
    if not disk.startswith("/dev/") or is_partition or not base:
        print("  Need a whole disk like /dev/sdb (not a partition like /dev/sdb1).")
        return False

    code = _run_persistence_helper(helper, disk)
    if code != 0:
        print(f"  Persistence helper exited with code {code}.")
        if _disk_looks_ventoy(disk):
            print("  Ventoy tip: open the Ventoy USB in File Manager (so it mounts),")
            print("  then re-run:  sudo picosoul-make-persistence " + disk)
            print("  Or: sudo modprobe exfat; sudo mount /dev/mapper/VentoyPart /mnt")
        print(f"  Try manually: sudo {helper} {disk}")
        return False

    # Verify a real persistence volume exists (helper used to print OK after failures)
    code_b, out_b, _ = run_cmd(
        ["lsblk", "-lnpo", "NAME,SIZE,LABEL", disk],
        timeout=15,
    )
    has_persist = False
    if code_b == 0 and out_b:
        for ln in out_b.splitlines():
            parts = ln.split(None, 2)
            if len(parts) >= 3 and parts[2].strip().lower() == "persistence":
                # Require more than tiny ESP-sized leftovers
                if "M" in parts[1] and parts[1].endswith("M"):
                    try:
                        if float(parts[1][:-1]) < 256:
                            continue
                    except ValueError:
                        pass
                has_persist = True
                print(f"  Verified: {parts[0]}  {parts[1]}  label=persistence")
                break
    if not has_persist:
        print("  ERROR: helper exited 0 but no LABEL=persistence partition ≥256 MiB found.")
        print("  Disk layout:")
        if out_b:
            print(out_b)
        print("  Do NOT reboot into PicoSoul (persistence) yet — it will fail.")
        print(f"  Re-run after updating the helper, or: sudo {helper} {disk}")
        return False

    print("  Persistence ready.")
    if _ask_yn("Reboot now so persistence activates? (recommended before installing apps)"):
        print("  Syncing disks…")
        run_cmd(["sync"], timeout=120)
        run_cmd(["sudo", "sync"], timeout=120)
        print("  Rebooting… After Ventoy, choose GRUB: PicoSoul (persistence)")
        run_cmd(["sudo", "reboot"], timeout=30)
        return True
    print("  Reboot later → Ventoy → PicoSoul ISO → GRUB: PicoSoul (persistence)")
    print("  Or: sudo reboot")
    return True


def _usb_picosoul_dirs() -> list[Path]:
    """Writable PicoSoul/ folders on removable media (Ventoy data partition, etc.)."""
    found: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        key = str(path)
        if key in seen:
            return
        if _writable_dir(path / "state") or _writable_dir(path):
            seen.add(key)
            found.append(path)

    def scan_mount(mount: Path) -> None:
        if not mount.is_dir():
            return
        # Existing PicoSoul/
        for name in ("PicoSoul", "picosoul"):
            candidate = mount / name
            if candidate.is_dir():
                add(candidate)
        # Auto-create on large writable USB/Ventoy volumes (not the tiny ISO fs)
        try:
            usage = shutil.disk_usage(mount)
        except OSError:
            return
        if usage.total < 4 * 1024**3:  # < 4 GiB → likely ISO/overlay, skip create
            return
        if not _writable_dir(mount):
            return
        created = mount / "PicoSoul"
        if _writable_dir(created):
            add(created)

    for root in (Path("/media"), Path("/mnt"), Path("/run/media")):
        if not root.is_dir():
            continue
        try:
            tops = list(root.iterdir())
        except OSError:
            continue
        for top in tops:
            scan_mount(top)
            if top.is_dir():
                try:
                    for sub in top.iterdir():
                        scan_mount(sub)
                except OSError:
                    pass
    return found


def _state_candidates() -> list[Path]:
    """Ordered dirs that may hold first_run.json (read + write)."""
    dirs: list[Path] = []
    env = os.environ.get("PICOSOUL_STATE_DIR", "").strip()
    if env:
        dirs.append(Path(env))
    dirs.append(Path("/var/lib/picosoul"))
    for usb in _usb_picosoul_dirs():
        dirs.append(usb / "state")
        dirs.append(usb)
    dirs.append(Path.home() / ".config" / "picosoul")
    dirs.append(config_dir())
    # dedupe
    out: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        key = str(d)
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


def _state_path() -> Path:
    """Prefer persistence / USB, then home (live user often cannot rely on RAM overlay)."""
    for candidate in _state_candidates():
        if _writable_dir(candidate):
            return candidate / STATE_NAME
    return Path.home() / ".config" / "picosoul" / STATE_NAME


def _load_state() -> dict[str, Any]:
    # Merge: first existing file wins (persistence/USB before ephemeral home)
    for candidate in _state_candidates():
        path = candidate / STATE_NAME
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("done", {})
                data.setdefault("skipped", {})
                return data
        except (OSError, json.JSONDecodeError):
            continue
    return {"done": {}, "skipped": {}}


def _save_state(state: dict[str, Any]) -> None:
    payload = json.dumps(state, indent=2) + "\n"
    written = 0
    # Write to primary + mirror onto every writable persistence/USB state dir
    targets: list[Path] = [_state_path()]
    for candidate in _state_candidates():
        if candidate in (Path("/var/lib/picosoul"),) or candidate.name == "state":
            targets.append(candidate / STATE_NAME)
    seen: set[str] = set()
    for path in targets:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        try:
            if not _writable_dir(path.parent):
                continue
            path.write_text(payload, encoding="utf-8")
            written += 1
        except OSError as exc:
            print(f"  (could not save first-run state to {path}: {exc})", file=sys.stderr)
    if written == 0:
        print("  (warning: first-run state not saved — will re-prompt next boot)", file=sys.stderr)


def _ask_yn(prompt: str) -> bool:
    if not sys.stdin.isatty():
        print(f"{prompt} [skipped: non-interactive]")
        return False
    try:
        answer = input(f"{prompt} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in {"y", "yes"}


def _bin_dir() -> Path:
    home = Path.home()
    d = home / ".local" / "bin"
    d.mkdir(parents=True, exist_ok=True)
    # Ensure PATH hint
    path_env = os.environ.get("PATH", "")
    if str(d) not in path_env.split(os.pathsep):
        os.environ["PATH"] = f"{d}{os.pathsep}{path_env}"
    return d


def _already_present(bundle: BundleOffer) -> str | None:
    for name in bundle.check_bins:
        hit = which(name)
        if hit:
            return hit
    return None


def _portable_write_dir() -> Path | None:
    """Best place to keep downloaded AppImages/tarballs across reboots."""
    env = os.environ.get("PICOSOUL_PORTABLE_DIR", "").strip()
    candidates: list[Path] = []
    if env:
        candidates.append(Path(env))
    candidates.append(Path("/var/lib/picosoul/portable"))
    for usb in _usb_picosoul_dirs():
        candidates.append(usb / "portable")
    candidates.append(Path.home() / "portable")
    for c in candidates:
        if _writable_dir(c):
            return c
    return None


def _portable_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get("PICOSOUL_PORTABLE_DIR", "").strip()
    if env:
        roots.append(Path(env))
    roots.extend(
        [
            Path("/var/lib/picosoul/portable"),
            project_root() / "portable",
            Path.home() / "portable",
        ]
    )
    for usb in _usb_picosoul_dirs():
        roots.append(usb / "portable")
        roots.append(usb / "bundles")
        roots.append(usb)
    # Common removable mount points (Ventoy / USB) — shallow scan only
    def _add_named(base: Path, depth: int = 0) -> None:
        if depth > 3 or not base.is_dir():
            return
        try:
            children = list(base.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir():
                continue
            name = child.name.lower()
            if name in {"portable", "bundles"}:
                roots.append(child)
            if name == "picosoul":
                roots.append(child)
                roots.append(child / "portable")
                roots.append(child / "bundles")
            if depth < 2:
                _add_named(child, depth + 1)

    for base in (Path("/media"), Path("/mnt"), Path("/run/media")):
        _add_named(base)

    # Dedupe existing dirs
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            key = str(r.resolve()) if r.exists() else str(r)
        except OSError:
            key = str(r)
        if key in seen:
            continue
        seen.add(key)
        if r.is_dir():
            out.append(r)
    return out


def _iter_files_shallow(root: Path, max_depth: int = 4):
    """Yield files under root without descending forever."""
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        depth = 0 if str(rel) == "." else len(rel.parts)
        if depth >= max_depth:
            dirnames[:] = []
        for name in filenames:
            yield Path(dirpath) / name


def _find_portable(bundle: BundleOffer) -> Path | None:
    if not bundle.portable_name_contains:
        return None
    needles = tuple(n.lower() for n in bundle.portable_name_contains)
    suffixes = tuple(s.lower() for s in bundle.portable_suffixes)

    candidates: list[Path] = []
    for root in _portable_roots():
        try:
            for path in _iter_files_shallow(root):
                low = path.name.lower()
                if not any(n in low for n in needles):
                    continue
                if suffixes and any(low.endswith(suf) for suf in suffixes):
                    candidates.append(path)
                    continue
                # Firefox official tarball: .../firefox/firefox
                if (
                    bundle.id == "browser"
                    and path.name == "firefox"
                    and os.access(path, os.X_OK)
                ):
                    candidates.append(path)
        except OSError:
            continue

    if not candidates:
        return None

    def rank(p: Path) -> tuple[int, int]:
        low = p.name.lower()
        app = 0 if low.endswith(".appimage") else 1
        return (app, len(str(p)))

    candidates.sort(key=rank)
    return candidates[0]


def _make_executable(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def _link_portable(bundle: BundleOffer, target: Path) -> Path:
    _make_executable(target)
    dest = _bin_dir() / bundle.link_name
    if dest.is_symlink() or dest.exists():
        dest.unlink()
    dest.symlink_to(target.resolve())
    return dest


def _desktop_dir() -> Path:
    """User Desktop folder (create if missing)."""
    for key in ("XDG_DESKTOP_DIR",):
        raw = os.environ.get(key, "").strip()
        if raw:
            p = Path(raw)
            p.mkdir(parents=True, exist_ok=True)
            return p
    # user-dirs.dirs
    ud = Path.home() / ".config" / "user-dirs.dirs"
    if ud.is_file():
        try:
            for ln in ud.read_text(encoding="utf-8", errors="replace").splitlines():
                if ln.startswith("XDG_DESKTOP_DIR="):
                    val = ln.split("=", 1)[1].strip().strip('"').replace("$HOME", str(Path.home()))
                    p = Path(val)
                    p.mkdir(parents=True, exist_ok=True)
                    return p
        except OSError:
            pass
    p = Path.home() / "Desktop"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _browser_kind_from_path(path: str | Path) -> str:
    low = str(path).lower()
    if "picosurf" in low:
        return "picosurf"
    if "brave" in low:
        return "brave"
    return "firefox"


def _icon_for_bundle(
    bundle: BundleOffer,
    exec_path: Path,
    *,
    flavor: str | None = None,
) -> str:
    """Prefer a real icon file next to a portable app; else a theme icon name."""
    parent = exec_path.parent
    candidates: list[Path] = []
    kind = flavor or (
        _browser_kind_from_path(exec_path) if bundle.id == "browser" else bundle.id
    )
    if kind in {"browser", "firefox"}:
        candidates.extend(
            [
                parent / "browser" / "chrome" / "icons" / "default" / "default128.png",
                parent / "chrome" / "icons" / "default" / "default128.png",
                parent / "browser" / "chrome" / "icons" / "default" / "default64.png",
            ]
        )
    for c in candidates:
        if c.is_file():
            return str(c.resolve())
    theme = {
        "browser": "firefox",
        "firefox": "firefox",
        "brave": "brave-browser",
        "picosurf": "web-browser",
        "office": "libreoffice-writer",
        "pdf": "evince",
        "media": "vlc",
        "photo": "eog",
    }.get(kind, bundle.link_name)
    return theme


def _display_name_for_bundle(bundle: BundleOffer, *, flavor: str | None = None) -> str:
    if bundle.id == "browser":
        if (flavor or "") == "brave":
            return "Brave"
        if (flavor or "") == "picosurf":
            return "PicoSurf"
        return "Firefox"
    return bundle.title.split("(")[0].strip()


def _install_desktop_launcher(
    bundle: BundleOffer,
    exec_cmd: str | Path,
    *,
    flavor: str | None = None,
    launcher_id: str | None = None,
) -> list[Path]:
    """
    Create .desktop launchers on ~/Desktop and in applications menu.
    exec_cmd: absolute binary path or command name on PATH.
    """
    if flavor is None and bundle.id == "browser":
        flavor = _browser_kind_from_path(exec_cmd)

    exe = Path(str(exec_cmd))
    if exe.is_file():
        exec_line = str(exe.resolve())
        icon = _icon_for_bundle(bundle, exe, flavor=flavor)
    else:
        hit = which(str(exec_cmd)) or which(bundle.link_name)
        if flavor == "brave":
            hit = which("brave-browser") or which("brave") or hit
        elif flavor == "picosurf":
            hit = which("picosurf") or hit
        if hit:
            exec_line = hit
            icon = _icon_for_bundle(bundle, Path(hit), flavor=flavor)
        else:
            if flavor == "brave":
                exec_line = "brave-browser"
            elif flavor == "picosurf":
                exec_line = "picosurf"
            else:
                exec_line = bundle.link_name
            icon = _icon_for_bundle(bundle, Path(exec_line), flavor=flavor)

    if flavor in {"brave", "picosurf", "firefox"} and which("picosoul-quiet"):
        exec_line = f"picosoul-quiet {exec_line}"
    if " " in exec_line:
        exec_field = f'"{exec_line}"' if not exec_line.startswith("picosoul-quiet ") else exec_line
    else:
        exec_field = exec_line

    name = _display_name_for_bundle(bundle, flavor=flavor)
    safe_name = launcher_id or (
        f"picosoul-{flavor}" if bundle.id == "browser" and flavor else f"picosoul-{bundle.id}"
    )
    categories = "Network;WebBrowser;" if bundle.id == "browser" else "Utility;"
    body = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            f"Name={name}",
            f"Comment=PicoSoul — {name}",
            f"Exec={exec_field}",
            f"Icon={icon}",
            "Terminal=false",
            f"Categories={categories}",
            "StartupNotify=true",
            "",
        ]
    )

    written: list[Path] = []
    app_dir = Path.home() / ".local" / "share" / "applications"
    desk_dir = _desktop_dir()
    for folder, fname in (
        (app_dir, f"{safe_name}.desktop"),
        (desk_dir, f"{safe_name}.desktop"),
    ):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / fname
            path.write_text(body, encoding="utf-8")
            _make_executable(path)
            if which("gio"):
                run_cmd(
                    ["gio", "set", str(path), "metadata::trusted", "true"],
                    timeout=5,
                )
            written.append(path)
        except OSError as exc:
            print(f"  (desktop launcher {folder}: {exc})")
    return written


def _ensure_desktop_for_bundle(
    bundle: BundleOffer,
    exec_hint: str | Path | None = None,
    *,
    flavor: str | None = None,
) -> None:
    """Create desktop/menu icons after install or when app already present."""
    target: str | Path
    if exec_hint:
        target = exec_hint
    else:
        existing = _already_present(bundle)
        if not existing:
            return
        target = existing
    if flavor is None and bundle.id == "browser":
        flavor = _browser_kind_from_path(target)
    paths = _install_desktop_launcher(bundle, target, flavor=flavor)
    if paths:
        print(f"  Desktop icon: {paths[-1]}")


def _apt_prefix() -> list[str]:
    return root_prefix()


def _http_reachable(url: str, *, timeout: int = 8) -> bool:
    """True only if we can complete an HTTP(S) request (not mere DNS/cache)."""
    if which("curl"):
        code, _, _ = run_cmd(
            [
                "curl",
                "-fsSIL",
                "--connect-timeout",
                str(max(2, timeout // 2)),
                "--max-time",
                str(timeout),
                "-o",
                "/dev/null",
                url,
            ],
            timeout=timeout + 5,
        )
        if code == 0:
            return True
    if which("wget"):
        code, _, _ = run_cmd(
            ["wget", "-q", "--spider", f"--timeout={timeout}", url],
            timeout=timeout + 5,
        )
        if code == 0:
            return True
    return False


def _network_ready() -> bool:
    """
    True only when the public internet is actually usable for downloads/apt.

    Do NOT trust `getent hosts 1.1.1.1` (IP lookups succeed offline) or stale
    DNS cache alone — persistence often leaves resolved names that cannot fetch.
    """
    for url in (
        "https://deb.debian.org/",
        "https://github.com/",
        "https://1.1.1.1/",
    ):
        if _http_reachable(url, timeout=8):
            return True
    return False


def _wifi_needs_connect() -> bool:
    """True when a Wi‑Fi radio exists but is not connected to an AP."""
    if not which("nmcli"):
        return False
    code, out, _ = run_cmd(
        ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
        timeout=15,
    )
    if code != 0 or not out:
        return False
    has_wifi = False
    connected = False
    for ln in out.splitlines():
        parts = ln.split(":")
        if len(parts) < 3 or parts[1] != "wifi":
            continue
        has_wifi = True
        state = parts[2].lower()
        if state.startswith("connected") or state == "connected":
            connected = True
    return has_wifi and not connected


def _sysfs_rfkill_unblock() -> None:
    """Unblock radios via sysfs when the rfkill binary is missing."""
    base = Path("/sys/class/rfkill")
    if not base.is_dir():
        return
    try:
        for entry in base.iterdir():
            soft = entry / "soft"
            if soft.is_file():
                try:
                    soft.write_text("0\n", encoding="utf-8")
                except OSError:
                    # May need root
                    run_cmd(
                        ["sudo", "-n", "tee", str(soft)],
                        timeout=5,
                        input_text="0\n",
                    )
    except OSError:
        pass


def _wifi_prepare_radios() -> None:
    """Unblock rfkill and turn Wi‑Fi radio on (laptop + USB adapters)."""
    if which("rfkill"):
        run_cmd(["rfkill", "unblock", "wifi"], timeout=10)
        run_cmd(["rfkill", "unblock", "wlan"], timeout=10)
        run_cmd(["rfkill", "unblock", "all"], timeout=10)
    else:
        _sysfs_rfkill_unblock()
    if which("nmcli"):
        run_cmd(["nmcli", "networking", "on"], timeout=10)
        run_cmd(["nmcli", "radio", "wifi", "on"], timeout=10)
        # Bring up wifi devices that exist but are down / unavailable
        code, out, _ = run_cmd(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
            timeout=15,
        )
        for ln in (out or "").splitlines():
            parts = ln.split(":")
            if len(parts) < 3 or parts[1] != "wifi":
                continue
            dev, state = parts[0], parts[2]
            run_cmd(["nmcli", "device", "set", dev, "managed", "yes"], timeout=10)
            if state in {"unavailable", "unmanaged", "disconnected"}:
                # Force a re-check after unblock (NM re-reads rfkill)
                run_cmd(["nmcli", "device", "wifi", "rescan", "ifname", dev], timeout=20)
                run_cmd(["ip", "link", "set", dev, "up"], timeout=10)


def _wifi_devices() -> list[str]:
    code, out, _ = run_cmd(
        ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
        timeout=15,
    )
    devs: list[str] = []
    for ln in (out or "").splitlines():
        parts = ln.split(":")
        if len(parts) >= 2 and parts[1] == "wifi":
            devs.append(f"{parts[0]} ({parts[2] if len(parts) > 2 else '?'})")
    return devs


def _wifi_scan() -> list[dict[str, str]]:
    """Return Wi‑Fi rows: ssid, signal, security, in_use."""
    if not which("nmcli"):
        return []
    _wifi_prepare_radios()
    run_cmd(["nmcli", "device", "wifi", "rescan"], timeout=20)
    time.sleep(3)
    code, out, _ = run_cmd(
        ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"],
        timeout=30,
    )
    if code != 0:
        return []
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for ln in (out or "").splitlines():
        # nmcli -t uses : but SSID can contain \: escapes
        parts: list[str] = []
        buf = ""
        escaped = False
        for ch in ln:
            if escaped:
                buf += ch
                escaped = False
                continue
            if ch == "\\":
                escaped = True
                continue
            if ch == ":":
                parts.append(buf)
                buf = ""
                continue
            buf += ch
        parts.append(buf)
        if len(parts) < 4:
            continue
        in_use, ssid, signal, security = parts[0], parts[1], parts[2], parts[3]
        if not ssid or ssid in seen:
            continue
        seen.add(ssid)
        rows.append(
            {
                "ssid": ssid,
                "signal": signal,
                "security": security,
                "in_use": in_use.strip() == "*",
            }
        )
    rows.sort(
        key=lambda r: int(r["signal"] or "0") if str(r["signal"]).isdigit() else 0,
        reverse=True,
    )
    return rows[:25]


def _wifi_connect(ssid: str, password: str | None) -> bool:
    argv = ["nmcli", "device", "wifi", "connect", ssid]
    if password:
        argv.extend(["password", password])
    # Prefer user session; fall back to sudo if needed
    code, out, err = run_cmd(argv, timeout=60)
    if code != 0 and which("sudo"):
        code, out, err = run_cmd(["sudo", "-n", *argv], timeout=60)
    if code != 0:
        print(f"  Connect failed: {(err or out)[:400]}")
        return False
    print(f"  Connected to “{ssid}”. Waiting for DNS…")
    for _ in range(10):
        time.sleep(1)
        if _network_ready():
            print("  Network ready.")
            return True
    print("  Linked to Wi‑Fi, but DNS is still not ready — wait a moment and retry.")
    return _network_ready()


def ensure_network_interactive() -> bool:
    """
    If offline (or Wi‑Fi present but not associated), offer nmcli connect.
    Returns True when HTTPS to the public internet works.
    """
    ready = _network_ready()
    wifi_down = _wifi_needs_connect()
    if ready and not wifi_down:
        return True

    if not which("nmcli"):
        if not ready:
            print("No network, and nmcli is not available (install NetworkManager).")
            print("Tip: use the desktop network applet, or run: nmtui")
        return ready

    print("", flush=True)
    print("━━ Network ━━", flush=True)
    if ready and wifi_down:
        print("Internet works, but Wi‑Fi is not connected (using another link?).", flush=True)
        print("You can still join Wi‑Fi for a portable connection.", flush=True)
    else:
        print("No working internet yet (downloads/apt need HTTPS).", flush=True)
        if wifi_down:
            print("Wi‑Fi radio is up but not connected to a network.", flush=True)
        print("Waiting for your answer…", flush=True)
    if not _ask_yn("Connect to Wi‑Fi now?"):
        print("OK — connect later via the network icon, or: nmtui")
        print("     then re-run setup with: picosoul-agent --first-run")
        return _network_ready()

    print("  Scanning for networks…", flush=True)
    _wifi_prepare_radios()
    time.sleep(2)
    devs = _wifi_devices()
    if devs:
        print("  Wi‑Fi devices: " + ", ".join(devs))
        if any("unavailable" in d for d in devs):
            print("  Devices show unavailable — usually soft-block or missing firmware.")
            print("  Diagnose:")
            print("    for f in /sys/class/rfkill/*/soft; do echo 0 | sudo tee $f; done")
            print("    nmcli radio wifi on ; nmcli device")
            print("    dmesg | grep -iE 'firmware|wlan|80211' | tail -30")
    else:
        print("  No Wi‑Fi device visible to NetworkManager yet.")
        print("  Run these and check output:")
        print("    nmcli device ; cat /sys/class/rfkill/*/type /sys/class/rfkill/*/soft")
        print("    lsusb ; lspci -nn | grep -i net")
        print("    dmesg | grep -iE 'wlan|firmware|80211|usb' | tail -40")
    rows = _wifi_scan()
    if not rows:
        print("  No Wi‑Fi networks found.")
        print("  Try (no rfkill binary needed):")
        print("    for f in /sys/class/rfkill/*/soft; do echo 0 | sudo tee $f; done")
        print("    nmcli radio wifi on ; nmcli device wifi rescan")
        print("  Or use: nmtui")
        print("  USB adapter: unplug/replug; onboard: check Fn+wireless / airplane key.")
        return False

    print("  Available networks:")
    for i, row in enumerate(rows, 1):
        mark = "*" if row["in_use"] else " "
        sec = row["security"] or "open"
        print(f"   {i:2}{mark}  {row['ssid']:<32}  signal {row['signal']:>3}  {sec}")

    if not sys.stdin.isatty():
        return False
    try:
        choice = input("  Enter number (or SSID), empty to cancel: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not choice:
        return False

    ssid = ""
    security = ""
    if choice.isdigit():
        idx = int(choice)
        if 1 <= idx <= len(rows):
            ssid = rows[idx - 1]["ssid"]
            security = rows[idx - 1]["security"]
    else:
        ssid = choice
        for row in rows:
            if row["ssid"] == ssid:
                security = row["security"]
                break

    if not ssid:
        print("  Invalid choice.")
        return False

    password: str | None = None
    needs_password = bool(security) and security not in {"--", ""}
    if needs_password:
        try:
            password = getpass.getpass(f"  Password for “{ssid}”: ")
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        if not password:
            print("  Empty password — cancelled.")
            return False

    return _wifi_connect(ssid, password)


def _hint_connect_network() -> None:
    print("  No network/DNS yet (cannot resolve deb.debian.org).")
    print("  Connect Wi‑Fi first, then re-run:  picosoul-agent --first-run")
    if which("nmcli"):
        print("  Tip: nmcli device wifi connect \"SSID\" password \"…\"")
        print("       or use the NetworkManager applet / run: nmtui")
    elif which("nmtui"):
        print("  Tip: run  nmtui  to connect.")


def _apt_install(packages: tuple[str, ...]) -> bool:
    if package_manager() != "apt":
        print("  apt not available on this system.")
        return False
    if not _network_ready():
        _hint_connect_network()
        return False
    if not _persistence_active():
        print("  Warning: no persistence partition mounted.")
        print("  apt installs live in RAM and disappear on reboot unless you run:")
        print("    lsblk ; sudo picosoul-make-persistence /dev/sdX")
        if not _ask_yn("  Continue apt install anyway (ephemeral)?"):
            return False
    from osagent.agent.app_installer import install_app

    print(f"  Installing (with debug_loop on failure): {' '.join(packages)}")
    result = install_app(
        list(packages),
        max_tries=3,
        max_debug_steps=10,
        update_first=True,
        on_progress=lambda m: print(f"  {m}", flush=True),
    )
    print(f"  {result.message}")
    if not result.ok:
        blob = (result.message or "").lower()
        if "resolving" in blob or "network" in blob:
            _hint_connect_network()
        return False
    print("  Installed.")
    return True


def _download_firefox_portable() -> Path | None:
    """Download Mozilla Firefox linux64 tarball into a persistence/USB portable dir."""
    dest_root = _portable_write_dir()
    if dest_root is None:
        print("  No writable portable directory (need persistence or USB PicoSoul/).")
        return None
    if not _network_ready():
        _hint_connect_network()
        return None
    url = "https://download.mozilla.org/?product=firefox-latest-ssl&os=linux64&lang=en-US"
    tarball = dest_root / "firefox-latest.tar.xz"
    print(f"  Downloading Firefox to {tarball} …")
    code, out, err = run_cmd(
        ["curl", "-fsSL", "-o", str(tarball), url],
        timeout=600,
    )
    if code != 0:
        code, out, err = run_cmd(
            ["wget", "-O", str(tarball), url],
            timeout=600,
        )
    if code != 0 or not tarball.is_file() or tarball.stat().st_size < 1_000_000:
        print(f"  Download failed: {(err or out)[:400]}")
        try:
            tarball.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    extract_dir = dest_root / "firefox-bundle"
    if extract_dir.exists():
        shutil.rmtree(extract_dir, ignore_errors=True)
    extract_dir.mkdir(parents=True, exist_ok=True)
    code, out, err = run_cmd(
        ["tar", "-xJf", str(tarball), "-C", str(extract_dir)],
        timeout=120,
    )
    if code != 0:
        print(f"  Extract failed: {(err or out)[:400]}")
        return None
    binary = extract_dir / "firefox" / "firefox"
    if not binary.is_file():
        # tarball may extract as extract_dir/firefox/firefox already
        hits = list(extract_dir.rglob("firefox"))
        binary = next((h for h in hits if h.is_file() and os.access(h, os.X_OK)), binary)
    if not binary.is_file():
        print("  Could not find firefox binary in tarball.")
        return None
    _make_executable(binary)
    print(f"  Portable Firefox ready: {binary}")
    return binary


def _install_brave() -> str | None:
    """Add Brave's official apt repo and install brave-browser. Returns binary path."""
    if package_manager() != "apt":
        print("  apt not available — cannot install Brave.")
        return None
    # Prefer Brave CDN reachability; fall back to generic internet check
    if not (
        _http_reachable(
            "https://brave-browser-apt-release.s3.brave.com/"
            "brave-browser-archive-keyring.gpg",
            timeout=12,
        )
        or _network_ready()
    ):
        _hint_connect_network()
        print("  Also need reachability to brave-browser-apt-release.s3.brave.com")
        return None
    if not _persistence_active():
        print("  Warning: no persistence — Brave repo + package may reset on reboot.")
        if not _ask_yn("  Continue Brave install anyway (ephemeral)?"):
            return None
    prefix = _apt_prefix()
    keyring = Path("/usr/share/keyrings/brave-browser-archive-keyring.gpg")
    sources = Path("/etc/apt/sources.list.d/brave-browser-release.sources")
    print("  Adding Brave apt repository…", flush=True)
    # Keyring
    if not keyring.is_file():
        tmp = Path("/tmp/brave-browser-archive-keyring.gpg")
        print("  Downloading Brave signing key…", flush=True)
        code, out, err = run_cmd(
            [
                "curl",
                "-fsSLo",
                str(tmp),
                "https://brave-browser-apt-release.s3.brave.com/brave-browser-archive-keyring.gpg",
            ],
            timeout=120,
        )
        if code != 0 or not tmp.is_file():
            print(f"  Failed to download Brave keyring: {(err or out)[:300]}")
            return None
        code, out, err = run_cmd(
            [*prefix, "install", "-m", "0644", str(tmp), str(keyring)],
            timeout=30,
        )
        if code != 0 or not keyring.is_file():
            print(f"  Failed to install keyring: {(err or out)[:300]}")
            print("  Tip: passwordless sudo is required (sudo -n).")
            return None
    # Sources (DEB822)
    src_body = (
        "Types: deb\n"
        "URIs: https://brave-browser-apt-release.s3.brave.com\n"
        "Suites: stable\n"
        "Components: main\n"
        "Architectures: amd64 arm64\n"
        "Signed-By: /usr/share/keyrings/brave-browser-archive-keyring.gpg\n"
    )
    tmp_src = Path("/tmp/brave-browser-release.sources")
    try:
        tmp_src.write_text(src_body, encoding="utf-8")
    except OSError as exc:
        print(f"  Could not write sources file: {exc}")
        return None
    code, out, err = run_cmd(
        [*prefix, "install", "-m", "0644", str(tmp_src), str(sources)],
        timeout=30,
    )
    if code != 0 or not sources.is_file():
        print(f"  Failed to install Brave apt source: {(err or out)[:300]}")
        print("  Tip: passwordless sudo is required (sudo -n).")
        return None
    print("  Brave repo ready — installing brave-browser (~100MB+)…", flush=True)
    if not _apt_install(("brave-browser",)):
        return None
    hit = which("brave-browser") or which("brave")
    if not hit:
        print("  brave-browser installed but not on PATH yet.")
        return "/usr/bin/brave-browser"
    return hit


# Official PicoSurf .deb (Tauri / WebKitGTK) hosted on GitHub.
# Deb control Package: is "pico-surf" (hyphen) — not "picosurf".
PICOSURF_DEB_URL = (
    "https://github.com/h-viseria/opensource/raw/main/picosurf/dist/"
    "PicoSurf_0.1.0_amd64.deb"
)
PICOSURF_DEB_NAME = "PicoSurf_0.1.0_amd64.deb"
# Actual dpkg names seen in the wild (current .deb uses pico-surf)
PICOSURF_DPKG_NAMES: tuple[str, ...] = ("pico-surf", "picosurf", "PicoSurf")
PICOSURF_RUNTIME_DEPS: tuple[str, ...] = (
    "libwebkit2gtk-4.1-0",
    "libgtk-3-0",
    "libayatana-appindicator3-1",
    "librsvg2-2",
    "ca-certificates",
)
_PICOSURF_LAST_ERROR: str = ""


def _picosurf_bin_present() -> bool:
    return bool(
        which("picosurf")
        or Path("/usr/bin/picosurf").is_file()
        or Path("/usr/bin/PicoSurf").is_file()
        or Path("/usr/local/bin/picosurf").is_file()
    )


def _picosurf_installed_dpkg_names() -> list[str]:
    """Return dpkg package names that own PicoSurf (may be empty if portable-only)."""
    found: list[str] = []
    for name in PICOSURF_DPKG_NAMES:
        code, out, _ = run_cmd(
            ["dpkg-query", "-W", "-f=${Status}", name],
            timeout=20,
        )
        if code == 0 and "installed" in (out or "").lower():
            found.append(name)
    # Also resolve via binary → package ownership
    for cand in (
        "/usr/bin/picosurf",
        "/usr/bin/PicoSurf",
        "/usr/local/bin/picosurf",
        which("picosurf") or "",
    ):
        if not cand or not Path(cand).is_file():
            continue
        code, out, _ = run_cmd(["dpkg-query", "-S", cand], timeout=20)
        if code != 0 or not (out or "").strip():
            continue
        # "pico-surf: /usr/bin/picosurf"
        pkg = (out or "").split(":", 1)[0].strip()
        if pkg and pkg not in found:
            found.append(pkg)
    return found


def _stop_picosurf_procs() -> None:
    run_cmd(["pkill", "-f", r"(^|/)picosurf(\s|$)"], timeout=10)
    run_cmd(["pkill", "-f", r"(^|/)PicoSurf(\s|$)"], timeout=10)


def _stop_brave_procs() -> None:
    run_cmd(["pkill", "-f", r"(^|/)brave-browser(\s|$)"], timeout=10)
    run_cmd(["pkill", "-f", r"(^|/)brave(\s|$)"], timeout=10)


def _cleanup_bundle_residuals(bundle_id: str, *, flavor: str | None = None) -> None:
    """Remove PicoSoul desktop stubs / portable symlinks after an uninstall."""
    bundle = next((b for b in BUNDLES if b.id == bundle_id), None)
    if bundle is None:
        return
    if bundle_id == "browser":
        bins: tuple[str, ...]
        extra: tuple[str, ...]
        if flavor == "brave":
            bins = ("brave-browser", "brave")
            extra = ("brave",)
        elif flavor == "picosurf":
            bins = ("picosurf", "PicoSurf")
            extra = ("picosurf", "pico-surf")
        elif flavor == "firefox":
            bins = ("firefox", "firefox-esr")
            extra = ("firefox",)
        else:
            bins = (
                "brave-browser",
                "brave",
                "firefox",
                "firefox-esr",
                "picosurf",
                "PicoSurf",
            )
            extra = ("brave", "firefox", "picosurf", "pico-surf")
        _unlink_portable_bin(bundle, bin_names=bins)
        _remove_desktop_stubs(bundle, extra_ids=extra)
    else:
        _unlink_portable_bin(bundle)
        _remove_desktop_stubs(bundle)
    try:
        from osagent.desktop_icons import sync_desktop_icons

        sync_desktop_icons(quiet=True)
    except Exception:
        pass


def install_brave_app(*, interactive: bool | None = None) -> "ToolResult":
    """Add Brave apt repo if needed and install brave-browser."""
    from osagent.tools.base import ToolResult

    _ = interactive
    hit = _install_brave()
    if not hit:
        return ToolResult(
            ok=False,
            message=(
                "Brave install failed (need network + Brave apt repo). "
                "Try again after Wi‑Fi is up."
            ),
            data={"packages": ["brave-browser"], "via": "brave_apt"},
        )
    bundle = next(b for b in BUNDLES if b.id == "browser")
    try:
        _ensure_desktop_for_bundle(bundle, hit, flavor="brave")
    except Exception as exc:
        print(f"  (desktop launcher: {exc})", flush=True)
    try:
        from osagent.desktop_icons import sync_desktop_icons

        sync_desktop_icons(quiet=True)
    except Exception:
        pass
    return ToolResult(
        ok=True,
        message=f"Installed Brave → {hit}",
        data={"packages": ["brave-browser"], "via": "brave_apt", "path": hit},
    )


def uninstall_brave_app(*, purge: bool = True) -> "ToolResult":
    """Remove Brave (brave-browser) + desktop stubs; leaves Firefox/PicoSurf alone."""
    from osagent.agent.app_installer import uninstall_app
    from osagent.tools.base import ToolResult

    _stop_brave_procs()
    result = uninstall_app(
        ["brave-browser"],
        max_debug_steps=8,
        purge=purge,
        on_progress=lambda m: print(f"  {m}", flush=True),
    )
    _cleanup_bundle_residuals("browser", flavor="brave")
    if result.ok:
        return ToolResult(
            ok=True,
            message="Removed Brave",
            data={"packages": ["brave-browser"], "purge": purge},
        )
    return ToolResult(
        ok=False,
        message=result.message or "Brave uninstall failed",
        data={"packages": ["brave-browser"], "purge": purge},
    )


def uninstall_firefox_app(*, purge: bool = True) -> "ToolResult":
    """Remove Firefox ESR/apt and/or portable symlink + desktop stubs."""
    from osagent.agent.app_installer import uninstall_app
    from osagent.tools.base import ToolResult

    run_cmd(["pkill", "-f", r"(^|/)firefox(-esr)?(\s|$)"], timeout=10)
    result = uninstall_app(
        ["firefox-esr", "firefox"],
        max_debug_steps=8,
        purge=purge,
        on_progress=lambda m: print(f"  {m}", flush=True),
    )
    # Portable tarball under persistence
    for root in (
        _portable_write_dir(),
        Path.home(),
    ):
        if root is None:
            continue
        for cand in (root / "firefox-bundle", root / "firefox"):
            nested = cand / "firefox" / "firefox"
            flat = cand / "firefox"
            if cand.is_dir() and (nested.is_file() or flat.is_file()):
                try:
                    shutil.rmtree(cand, ignore_errors=True)
                except OSError:
                    pass
    _cleanup_bundle_residuals("browser", flavor="firefox")
    if result.ok:
        return ToolResult(
            ok=True,
            message="Removed Firefox",
            data={"packages": ["firefox-esr", "firefox"], "purge": purge},
        )
    return ToolResult(
        ok=False,
        message=result.message or "Firefox uninstall failed",
        data={"packages": ["firefox-esr", "firefox"], "purge": purge},
    )


def _refresh_picosurf_desktop(prefix: list[str]) -> None:
    run_cmd(
        [*prefix, "gtk-update-icon-cache", "-f", "-q", "/usr/share/icons/hicolor"],
        timeout=60,
    )
    run_cmd(
        [*prefix, "update-desktop-database", "-q", "/usr/share/applications"],
        timeout=60,
    )


def _picosurf_extract_fallback(deb_path: Path, prefix: list[str]) -> tuple[bool, str]:
    """Last resort when dpkg cannot open the triggers lock even after repair."""
    print("  Extracting PicoSurf files without dpkg trigger processing…", flush=True)
    code, out, err = run_cmd(
        [*prefix, "dpkg-deb", "-x", str(deb_path.resolve()), "/"],
        timeout=180,
        capture=True,
    )
    detail = ((err or "") + "\n" + (out or "")).strip()
    if code != 0:
        return False, detail[:400] or f"dpkg-deb -x exited {code}"
    binary = Path("/usr/bin/picosurf")
    if not binary.is_file():
        return False, "dpkg-deb extract finished but /usr/bin/picosurf is missing"
    run_cmd([*prefix, "chmod", "755", str(binary)], timeout=15)
    _refresh_picosurf_desktop(prefix)
    return True, "extracted PicoSurf without dpkg triggers"


def _install_local_deb(deb_path: Path, *, reinstall: bool = False) -> tuple[bool, str]:
    """Install a local .deb via apt-get (resolves Depends)."""
    if not deb_path.is_file():
        msg = f"Deb not found: {deb_path}"
        print(f"  {msg}")
        return False, msg
    prefix = _apt_prefix()
    from osagent.apt_retry import (
        apt_env,
        apt_log_opts,
        dpkg_admin_snapshot,
        ensure_dpkg_admin,
        looks_like_triggers_lock,
        repair_step,
    )

    admin = ensure_dpkg_admin()
    if not admin.ok:
        print(f"  {admin.detail}", flush=True)
        return False, admin.detail

    apt_cmd = [
        *prefix,
        "apt-get",
        *apt_log_opts(),
        "install",
        "-y",
    ]
    if reinstall:
        apt_cmd.append("--reinstall")
    apt_cmd.extend(["--", str(deb_path.resolve())])

    print(f"  apt-get install {deb_path.name}…", flush=True)
    code, out, err = run_cmd(
        apt_cmd,
        timeout=900,
        env=apt_env(),
        capture=True,
    )
    detail = ((err or "") + "\n" + (out or "")).strip()
    if detail:
        print(detail[-2500:], flush=True)
    if code == 0:
        return True, "OK"

    print(f"  apt install of .deb failed (exit {code})", flush=True)
    blob = detail.lower()
    triggers_failed = looks_like_triggers_lock(blob)
    if triggers_failed or any(
        s in blob
        for s in (
            "dpkg was interrupted",
            "dpkg: error",
        )
    ):
        repair_step("ensure_dpkg_admin")
        repair_step("dpkg_configure")
        repair_step("apt_fix_broken")
        retry_cmd = [
            *prefix,
            "apt-get",
            *apt_log_opts(),
            "install",
            "-y",
        ]
        if reinstall:
            retry_cmd.append("--reinstall")
        retry_cmd.extend(["--", str(deb_path.resolve())])
        code_r, out_r, err_r = run_cmd(
            retry_cmd,
            timeout=900,
            env=apt_env(),
            capture=True,
        )
        detail_r = ((err_r or "") + "\n" + (out_r or "")).strip()
        if detail_r:
            print(detail_r[-1500:], flush=True)
        if code_r == 0:
            return True, "OK"
        detail = detail_r or detail
        triggers_failed = triggers_failed or looks_like_triggers_lock(detail)

    # Fallback: dpkg then fix deps
    code2, out2, err2 = run_cmd(
        [*prefix, "dpkg", "-i", "--", str(deb_path.resolve())],
        timeout=300,
        capture=True,
    )
    detail2 = ((err2 or "") + "\n" + (out2 or "")).strip()
    if detail2:
        print(detail2[-1500:], flush=True)
    if code2 == 0:
        return True, "OK"
    run_cmd(
        [*prefix, "apt-get", *apt_log_opts(), "-y", "-f", "install"],
        timeout=600,
        env=apt_env(),
        capture=True,
    )
    code3, out3, err3 = run_cmd(
        [*prefix, "dpkg", "--force-depends", "-i", "--", str(deb_path.resolve())],
        timeout=300,
        capture=True,
    )
    detail3 = ((err3 or "") + "\n" + (out3 or "")).strip()
    if code3 == 0 and _picosurf_bin_present():
        return True, "OK"
    fail = (detail3 or detail2 or detail or f"dpkg -i exited {code3}")[:500]
    triggers_failed = triggers_failed or looks_like_triggers_lock(fail)
    if triggers_failed:
        repair_step("ensure_dpkg_admin")
        ok_x, detail_x = _picosurf_extract_fallback(deb_path, prefix)
        if ok_x:
            print(f"  {detail_x}", flush=True)
            return True, detail_x
        fail = (detail_x or fail)[:400]
    snap = dpkg_admin_snapshot()
    print(f"  dpkg -i failed: {fail}")
    if snap:
        print(f"  {snap}", flush=True)
        fail = f"{fail} | {snap}"
    return False, fail[:700]


def _install_picosurf(
    *,
    interactive: bool | None = None,
    force: bool = False,
) -> str | None:
    """Download PicoSurf .deb + WebKitGTK runtime deps, install. Returns binary path."""
    global _PICOSURF_LAST_ERROR
    _PICOSURF_LAST_ERROR = ""
    ask = sys.stdin.isatty() if interactive is None else bool(interactive)
    if package_manager() != "apt":
        print("  apt not available — cannot install PicoSurf.")
        _PICOSURF_LAST_ERROR = "apt not available"
        return None
    if _picosurf_bin_present() and not force:
        hit = which("picosurf") or "/usr/bin/picosurf"
        print(f"  PicoSurf already installed ({hit})")
        print("  Tip: say 'reinstall picosurf' to fetch the latest .deb.", flush=True)
        return hit
    if force and _picosurf_bin_present():
        print("  Reinstalling PicoSurf from latest GitHub .deb…", flush=True)
        _stop_picosurf_procs()
    from osagent.apt_retry import ensure_dpkg_admin

    admin = ensure_dpkg_admin()
    if not admin.ok:
        print(f"  {admin.detail}", flush=True)
        _PICOSURF_LAST_ERROR = admin.detail
        return None
    if not (
        _http_reachable(PICOSURF_DEB_URL, timeout=12) or _network_ready()
    ):
        _hint_connect_network()
        print("  Also need GitHub reachability for the PicoSurf .deb.")
        _PICOSURF_LAST_ERROR = "network/GitHub not reachable for PicoSurf .deb"
        return None
    if not _persistence_active():
        print("  Warning: no persistence — PicoSurf may reset on reboot.")
        if ask:
            if not _ask_yn("  Continue PicoSurf install anyway (ephemeral)?"):
                return None
        else:
            print("  Continuing without persistence (agent/non-interactive).", flush=True)

    # Runtime deps via the same install_app path as every other package
    # (apt_retry: drop *-updates, disable PDiffs, reset MergeList, then install).
    print("  Installing PicoSurf runtime deps (WebKitGTK)…", flush=True)
    from osagent.agent.app_installer import install_app
    from osagent.apt_retry import pkg_installed

    deps = install_app(
        list(PICOSURF_RUNTIME_DEPS),
        max_tries=5,
        max_debug_steps=10,
        update_first=True,
        on_progress=lambda m: print(f"  {m}", flush=True),
    )
    webkit = "libwebkit2gtk-4.1-0"
    if not deps.ok and not pkg_installed(webkit):
        print(f"  Runtime deps failed: {deps.message}", flush=True)
        _PICOSURF_LAST_ERROR = deps.message or "runtime deps failed"
        return None
    if not deps.ok:
        print(f"  Warning: some PicoSurf deps: {deps.message}", flush=True)

    # PicoSurf .deb: system cache only — never user Downloads / home layout
    dest_dir = Path("/var/lib/picosoul/cache")
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        dest_dir = Path("/tmp/picosoul-cache")
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            dest_dir = Path("/tmp")
    deb = dest_dir / PICOSURF_DEB_NAME
    # Always re-fetch on force so we do not reuse a stale local copy
    if force and deb.is_file():
        try:
            deb.unlink()
        except OSError:
            pass
    print(f"  Downloading PicoSurf (~5 MB) → {deb} …", flush=True)
    code, out, err = run_cmd(
        ["curl", "-fL", "--retry", "3", "-o", str(deb), PICOSURF_DEB_URL],
        timeout=300,
        capture=False,
    )
    if code != 0 or not deb.is_file() or deb.stat().st_size < 100_000:
        code, out, err = run_cmd(
            ["wget", "-O", str(deb), PICOSURF_DEB_URL],
            timeout=300,
            capture=False,
        )
    if code != 0 or not deb.is_file() or deb.stat().st_size < 100_000:
        print(f"  Download failed: {(err or out)[:400]}")
        try:
            deb.unlink(missing_ok=True)
        except OSError:
            pass
        _PICOSURF_LAST_ERROR = f"PicoSurf .deb download failed: {(err or out or '')[:300]}"
        return None

    ok_deb, deb_detail = _install_local_deb(deb, reinstall=force)
    if not ok_deb:
        _PICOSURF_LAST_ERROR = deb_detail or "dpkg/apt install of PicoSurf .deb failed"
        return None
    hit = which("picosurf")
    if not hit:
        for cand in (
            "/usr/bin/picosurf",
            "/usr/local/bin/picosurf",
            "/usr/bin/PicoSurf",
        ):
            if Path(cand).is_file():
                hit = cand
                break
    if not hit:
        print("  PicoSurf .deb installed but binary not found on PATH.")
        return "/usr/bin/picosurf"
    print(f"  PicoSurf ready: {hit}", flush=True)
    return hit


def install_picosurf_app(
    *,
    interactive: bool | None = None,
    force: bool = False,
) -> "ToolResult":
    """
    Agent / CLI entry: install PicoSurf from GitHub .deb (not Debian apt name).
    Safe alongside Brave/Firefox — does not remove other browsers.
    Package name inside the .deb is ``pico-surf``.
    """
    from osagent.tools.base import ToolResult

    hit = _install_picosurf(interactive=interactive, force=force)
    if not hit:
        detail = _PICOSURF_LAST_ERROR
        msg = (
            "PicoSurf install failed (network, deps, or .deb). "
            "Needs GitHub + libwebkit2gtk-4.1-0 from Debian apt."
        )
        if detail:
            msg = f"{msg}\nDetail: {detail[:500]}"
        return ToolResult(
            ok=False,
            message=msg,
            data={
                "packages": ["pico-surf"],
                "via": "picosurf_deb",
                "deps_error": detail or None,
            },
        )
    bundle = next(b for b in BUNDLES if b.id == "browser")
    try:
        _ensure_desktop_for_bundle(bundle, hit, flavor="picosurf")
    except Exception as exc:
        print(f"  (desktop launcher: {exc})", flush=True)
    try:
        from osagent.desktop_icons import sync_desktop_icons

        sync_desktop_icons(quiet=True)
    except Exception:
        pass
    verb = "Reinstalled" if force else "Installed"
    return ToolResult(
        ok=True,
        message=f"{verb} PicoSurf → {hit}",
        data={
            "packages": ["pico-surf"],
            "via": "picosurf_deb",
            "path": hit,
            "force": force,
        },
    )


def uninstall_picosurf_app(*, purge: bool = True) -> "ToolResult":
    """
    Remove PicoSurf .deb + desktop stubs (leaves Brave/Firefox alone).

    The published .deb registers as ``pico-surf`` (hyphen). Older code purged
    ``picosurf``, which made apt fail and spin debug[1]…debug[10].
    """
    from osagent.tools.base import ToolResult

    _stop_picosurf_procs()
    pkgs = _picosurf_installed_dpkg_names()
    # Always try the real package id even if dpkg-query missed it
    for name in PICOSURF_DPKG_NAMES:
        if name not in pkgs:
            pkgs.append(name)

    prefix = _apt_prefix()
    from osagent.apt_retry import apt_env, apt_log_opts

    action = "purge" if purge else "remove"
    removed: list[str] = []
    errors: list[str] = []

    # Prefer a single apt-get with known names (no debug_loop — wrong name ≠ repairable)
    cmd = [
        *prefix,
        "apt-get",
        *apt_log_opts(),
        action,
        "-y",
        "--",
        *pkgs,
    ]
    print(f"  apt-get {action} {' '.join(pkgs)}…", flush=True)
    code, out, err = run_cmd(cmd, timeout=300, env=apt_env())
    blob = ((err or "") + "\n" + (out or "")).strip()
    if code == 0:
        removed = list(pkgs)
    else:
        # Per-package dpkg fallback (ignores "not installed")
        for name in pkgs:
            c2, o2, e2 = run_cmd(
                [*prefix, "dpkg", "--" + ("purge" if purge else "remove"), name],
                timeout=120,
            )
            detail = ((e2 or "") + "\n" + (o2 or "")).lower()
            if c2 == 0:
                removed.append(name)
            elif "not installed" in detail or "is not installed" in detail:
                continue
            else:
                errors.append(f"{name}: {(e2 or o2 or blob)[:200]}")

    # Orphan binaries / portable copies when package never registered
    for path in (
        Path("/usr/bin/picosurf"),
        Path("/usr/bin/PicoSurf"),
        Path("/usr/local/bin/picosurf"),
    ):
        if path.is_file() or path.is_symlink():
            c3, _, e3 = run_cmd([*prefix, "rm", "-f", "--", str(path)], timeout=30)
            if c3 != 0 and path.exists():
                errors.append(f"could not remove {path}: {e3[:120]}")

    _cleanup_bundle_residuals("browser", flavor="picosurf")

    still = _picosurf_bin_present() or bool(_picosurf_installed_dpkg_names())
    if not still:
        return ToolResult(
            ok=True,
            message="Removed PicoSurf (package pico-surf)",
            data={
                "packages": removed or ["pico-surf"],
                "purge": purge,
                "via": "picosurf_deb",
            },
        )
    return ToolResult(
        ok=False,
        message=(
            "PicoSurf uninstall incomplete. "
            + ("; ".join(errors) if errors else blob[:300] or "binary still present")
            + " — try: sudo apt-get purge -y pico-surf"
        ),
        data={"packages": pkgs, "purge": purge, "errors": errors},
    )


def _ask_menu(prompt: str, options: list[tuple[str, str]]) -> str | None:
    """options: (id, label). Returns id or None if skip/empty."""
    print(prompt)
    for i, (_oid, label) in enumerate(options, 1):
        print(f"   {i}  {label}")
    print("   0  Skip")
    if not sys.stdin.isatty():
        return None
    try:
        raw = input("  Enter number [0=skip]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not raw or raw == "0":
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(options):
        return options[int(raw) - 1][0]
    return None


def _offer_browser(bundle: BundleOffer) -> dict[str, Any] | None:
    """
    Offer Firefox (portable / apt) or Brave. Returns done-info dict or None if skipped.
    Always creates desktop icons on success.
    """
    existing = _already_present(bundle)
    if existing:
        flavor = _browser_kind_from_path(existing)
        print(f"• Browser: already available ({existing})")
        _ensure_desktop_for_bundle(bundle, existing, flavor=flavor)
        return {"via": "existing", "path": existing, "flavor": flavor}

    portable = _find_portable(bundle)
    options: list[tuple[str, str]] = []
    # PicoSurf first — lightweight privacy browser (official .deb)
    if package_manager() == "apt":
        options.append(
            (
                "picosurf_deb",
                "PicoSurf (privacy browser + local AI — .deb from GitHub)",
            )
        )
    if portable and "brave" not in portable.name.lower() and "picosurf" not in portable.name.lower():
        options.append(("firefox_portable_usb", f"Firefox portable on USB ({portable.name})"))
    options.append(("firefox_portable_dl", "Firefox (download portable tarball)"))
    if package_manager() == "apt":
        options.append(("firefox_apt", "Firefox ESR (Debian apt)"))
        options.append(("brave_apt", "Brave (official apt — Chromium-based, often snappier)"))
    if portable and "brave" in portable.name.lower():
        options.insert(0, ("brave_portable", f"Brave portable on USB ({portable.name})"))
    if portable and "picosurf" in portable.name.lower():
        options.insert(0, ("picosurf_portable", f"PicoSurf portable on USB ({portable.name})"))

    print("• Web browser")
    choice = _ask_menu("  Choose a browser to install:", options)
    if not choice:
        return None

    if choice == "picosurf_deb":
        hit = _install_picosurf()
        if hit:
            _ensure_desktop_for_bundle(bundle, hit, flavor="picosurf")
            return {
                "via": "picosurf_deb",
                "packages": ["picosurf"],
                "flavor": "picosurf",
                "path": hit,
            }
        return None

    if choice == "picosurf_portable" and portable:
        try:
            dest = _bin_dir() / "picosurf"
            if dest.is_symlink() or dest.exists():
                dest.unlink()
            _make_executable(portable)
            dest.symlink_to(portable.resolve())
            print(f"  Linked as {dest}")
            _ensure_desktop_for_bundle(bundle, portable, flavor="picosurf")
            return {"via": "portable", "path": str(portable), "flavor": "picosurf"}
        except OSError as exc:
            print(f"  Failed to link: {exc}")
            return None

    if choice == "firefox_portable_usb" and portable:
        try:
            link = _link_portable(bundle, portable)
            print(f"  Linked as {link}")
            _ensure_desktop_for_bundle(bundle, portable, flavor="firefox")
            return {"via": "portable", "path": str(portable), "flavor": "firefox"}
        except OSError as exc:
            print(f"  Failed to link: {exc}")
            return None

    if choice == "brave_portable" and portable:
        try:
            dest = _bin_dir() / "brave-browser"
            if dest.is_symlink() or dest.exists():
                dest.unlink()
            _make_executable(portable)
            dest.symlink_to(portable.resolve())
            print(f"  Linked as {dest}")
            _ensure_desktop_for_bundle(bundle, portable, flavor="brave")
            return {"via": "portable", "path": str(portable), "flavor": "brave"}
        except OSError as exc:
            print(f"  Failed to link: {exc}")
            return None

    if choice == "firefox_portable_dl":
        got = _download_firefox_portable()
        if not got:
            return None
        try:
            link = _link_portable(bundle, got)
            print(f"  Linked as {link}")
            _ensure_desktop_for_bundle(bundle, got, flavor="firefox")
            return {"via": "portable_download", "path": str(got), "flavor": "firefox"}
        except OSError as exc:
            print(f"  Link failed: {exc}")
            return None

    if choice == "firefox_apt":
        if _apt_install(("firefox-esr",)):
            hit = which("firefox-esr") or which("firefox") or "firefox-esr"
            _ensure_desktop_for_bundle(bundle, hit, flavor="firefox")
            return {"via": "apt", "packages": ["firefox-esr"], "flavor": "firefox", "path": hit}
        return None

    if choice == "brave_apt":
        hit = _install_brave()
        if hit:
            _ensure_desktop_for_bundle(bundle, hit, flavor="brave")
            return {"via": "brave_apt", "packages": ["brave-browser"], "flavor": "brave", "path": hit}
        return None

    return None


def _bundle_enabled(bundle: BundleOffer, fr: FirstRunConfig) -> bool:
    if bundle.id == "browser":
        return fr.ask_browser
    if bundle.id == "office":
        return fr.ask_office
    if bundle.id == "pdf":
        return fr.ask_pdf
    if bundle.id == "media":
        return fr.ask_media
    if bundle.id == "photo":
        return bool(getattr(fr, "ask_photo", True))
    return True


def _browser_flavors_installed() -> list[tuple[str, str, list[str], tuple[str, ...]]]:
    """
    Detect installed browser flavors for uninstall prompts.
    Returns (flavor_id, label, apt_packages, bin_names).
    """
    flavors: list[tuple[str, str, list[str], tuple[str, ...]]] = []
    if _picosurf_bin_present() or _picosurf_installed_dpkg_names():
        flavors.append(
            (
                "picosurf",
                "PicoSurf browser",
                ["pico-surf"],
                ("picosurf",),
            )
        )
    if which("brave-browser") or which("brave"):
        flavors.append(
            (
                "brave",
                "Brave browser",
                ["brave-browser"],
                ("brave-browser", "brave"),
            )
        )
    ff_pkg: list[str] = []
    if which("firefox-esr"):
        ff_pkg = ["firefox-esr"]
    elif which("firefox"):
        ff_path = (which("firefox") or "").lower()
        if "snap" not in ff_path:
            ff_pkg = ["firefox"]
    if ff_pkg or which("firefox") or which("firefox-esr"):
        flavors.append(
            (
                "firefox",
                "Firefox browser",
                ff_pkg,
                ("firefox", "firefox-esr"),
            )
        )
    return flavors


def _desktop_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        from osagent.desktop_icons import desktop_dir

        roots.append(desktop_dir())
    except Exception:
        roots.append(Path.home() / "Desktop")
    roots.append(Path.home() / ".local" / "share" / "applications")
    return roots


def _remove_desktop_stubs(
    bundle: BundleOffer, *, extra_ids: tuple[str, ...] = ()
) -> None:
    patterns = [
        f"picosoul-{bundle.id}*.desktop",
        f"picosoul-{bundle.link_name}*.desktop",
    ]
    if bundle.id == "browser":
        patterns.extend(
            [
                "picosoul-brave*.desktop",
                "picosoul-firefox*.desktop",
                "picosoul-picosurf*.desktop",
                "picosoul-browser*.desktop",
            ]
        )
    if bundle.id == "office":
        patterns.extend(
            [
                "picosoul-libreoffice*.desktop",
                "picosoul-writer*.desktop",
                "picosoul-calc*.desktop",
                "picosoul-impress*.desktop",
            ]
        )
    if bundle.id == "pdf":
        patterns.append("picosoul-evince*.desktop")
    if bundle.id == "media":
        patterns.append("picosoul-vlc*.desktop")
    if bundle.id == "photo":
        patterns.extend(["picosoul-eog*.desktop", "picosoul-photo*.desktop"])
    for eid in extra_ids:
        patterns.append(f"picosoul-{eid}*.desktop")
    for root in _desktop_roots():
        if not root.is_dir():
            continue
        for pat in patterns:
            for p in root.glob(pat):
                try:
                    p.unlink()
                except OSError:
                    pass


def _unlink_portable_bin(
    bundle: BundleOffer, *, bin_names: tuple[str, ...] | None = None
) -> None:
    bind = _bin_dir()
    names = set(bin_names) if bin_names is not None else {bundle.link_name, *bundle.check_bins}
    if bin_names is None and bundle.id == "browser":
        names.update(
            {"brave-browser", "brave", "firefox", "firefox-esr", "picosurf"}
        )
    for name in names:
        link = bind / name
        try:
            # Only remove symlinks we created under ~/.local/bin
            if link.is_symlink():
                link.unlink()
        except OSError:
            pass


def _apt_remove_packages(pkgs: list[str]) -> bool:
    if not pkgs:
        return True
    # Dedicated removers for apps whose apt id ≠ what users type
    norm = {p.lower().replace("_", "-") for p in pkgs}
    flat = {p.lower().replace("-", "").replace("_", "") for p in pkgs}
    if flat & {"picosurf"} or norm & {"pico-surf"}:
        result = uninstall_picosurf_app(purge=True)
        print(f"  {result.message}")
        return bool(result.ok)
    if norm & {"brave", "brave-browser"}:
        result = uninstall_brave_app(purge=True)
        print(f"  {result.message}")
        return bool(result.ok)
    if norm & {"firefox", "firefox-esr"}:
        result = uninstall_firefox_app(purge=True)
        print(f"  {result.message}")
        return bool(result.ok)
    if package_manager() != "apt":
        return True
    from osagent.agent.app_installer import uninstall_app

    result = uninstall_app(
        pkgs,
        max_debug_steps=8,
        purge=False,
        on_progress=lambda m: print(f"  {m}", flush=True),
    )
    print(f"  {result.message}")
    # Clean PicoSoul stubs for known apt bundles (LO / VLC / PDF / photo)
    if any(p.startswith("libreoffice") for p in norm) or "office" in norm:
        _cleanup_bundle_residuals("office")
    elif "vlc" in norm:
        _cleanup_bundle_residuals("media")
    elif "evince" in norm:
        _cleanup_bundle_residuals("pdf")
    elif "eog" in norm:
        _cleanup_bundle_residuals("photo")
    return bool(result.ok)


def run_uninstall_apps_setup(*, host: HostOS) -> None:
    """
    Interactive no-LLM uninstall for key apps (browser / LibreOffice / PDF / VLC / photo).
    Mirrors first-run but removes packages when the user confirms.
    """
    if host != HostOS.LINUX:
        print("App remove setup is for Linux / PicoSoul live.")
        return
    if not sys.stdin.isatty():
        print("App remove setup needs an interactive terminal.")
        return

    print("")
    print("━━ PicoSoul remove apps (no AI required) ━━")
    print("Only apps detected as installed are listed. Default answer is No.")
    print("")

    state = _load_state()
    done: dict[str, Any] = dict(state.get("done") or {})
    skipped: dict[str, Any] = dict(state.get("skipped") or {})
    removed_any = False
    browser_removed = False

    for bundle in BUNDLES:
        if bundle.id == "browser":
            flavors = _browser_flavors_installed()
            portable_only = bool(_already_present(bundle)) and not flavors
            if not flavors and not portable_only:
                continue
            for flavor_id, label, pkgs, bins in flavors:
                print(f"• {label}")
                found = " / ".join(b for b in bins if which(b)) or ", ".join(pkgs) or flavor_id
                print(f"  Found: {found}")
                print(
                    f"  apt remove: {', '.join(pkgs) if pkgs else '(portable/symlink only)'}"
                )
                if not _ask_yn("  Uninstall / remove this app now?"):
                    continue
                ok = _apt_remove_packages(pkgs)
                _unlink_portable_bin(bundle, bin_names=bins)
                _remove_desktop_stubs(bundle, extra_ids=(flavor_id,))
                if ok:
                    browser_removed = True
                    removed_any = True
                    print("  Removed.")
            if portable_only:
                print(f"• {bundle.title} (portable)")
                print(f"  Found: {_already_present(bundle)}")
                print("  apt remove: (portable/symlink only)")
                if _ask_yn("  Uninstall / remove this app now?"):
                    _unlink_portable_bin(bundle)
                    _remove_desktop_stubs(bundle)
                    browser_removed = True
                    removed_any = True
                    print("  Removed.")
            if browser_removed:
                done.pop(bundle.id, None)
                skipped[bundle.id] = {"reason": "uninstalled"}
            continue

        present = _already_present(bundle)
        if not present:
            continue
        pkgs = list(bundle.apt_packages)
        print(f"• {bundle.title}")
        print(f"  Found: {present}")
        print(f"  apt remove: {', '.join(pkgs)}")
        if not _ask_yn("  Uninstall / remove this app now?"):
            continue
        ok = _apt_remove_packages(pkgs)
        _unlink_portable_bin(bundle)
        _remove_desktop_stubs(bundle)
        if ok:
            done.pop(bundle.id, None)
            skipped[bundle.id] = {"reason": "uninstalled"}
            removed_any = True
            print("  Removed.")

    state["done"] = done
    state["skipped"] = skipped
    _save_state(state)

    if removed_any:
        try:
            from osagent.desktop_icons import sync_desktop_icons

            print("")
            print("• Refreshing desktop icons…")
            sync_desktop_icons(quiet=False)
        except Exception as exc:
            print(f"  (desktop icon sync: {exc})")
    else:
        print("Nothing removed.")

    print("")
    print("Done. Re-install anytime: picosoul-agent --first-run")
    print("Remove apps again: picosoul-agent --remove-apps")
    print("  or: picosoul-remove-apps")
    print("")


def run_first_run_setup(
    *,
    host: HostOS,
    fr: FirstRunConfig,
    force: bool = False,
) -> None:
    """Interactive first-run prompts. Safe to call repeatedly; uses saved state."""
    if host != HostOS.LINUX:
        return
    if not fr.enabled and not force:
        return
    if not sys.stdin.isatty() and not force:
        return

    state = _load_state()
    done: dict[str, Any] = dict(state.get("done") or {})
    skipped: dict[str, Any] = dict(state.get("skipped") or {})

    print("")
    print("━━ PicoSoul first-run setup (no AI required) ━━")
    try:
        from osagent.home_layout import ensure_home_layout, home

        ensure_home_layout(quiet=False)
        print(f"  Tip: Desktop → My Files opens {home()} (not /var or /mnt).")
    except Exception:
        pass
    print("Optional apps — default is No. Portable USB bundles are preferred over apt.")
    if _persistence_active():
        print("Persistence: active — installs and settings should survive reboot.")
        try:
            Path("/var/lib/picosoul/.persistence_ok").write_text("1\n", encoding="utf-8")
        except OSError:
            pass
    else:
        exists, where = _persistence_volume_exists()
        if exists:
            print("Persistence: present on USB but not mounted this boot.")
            print(f"  ({where})")
            print("  Reboot → GRUB: PicoSoul (persistence)")
        else:
            print("Persistence: NOT active — settings may reset on reboot.")
            print("  (Agent already offered setup at start; re-run after: sudo reboot)")
            print("  Or: sudo picosoul-make-persistence /dev/sdX && sudo reboot")
    if not _network_ready():
        print("Network/DNS not ready — downloads/apt will be skipped until you connect Wi‑Fi.")
    print("")

    for bundle in BUNDLES:
        if not _bundle_enabled(bundle, fr):
            continue
        if not force and (bundle.id in done or bundle.id in skipped):
            continue

        # Browser: Firefox or Brave (icons always created on success)
        if bundle.id == "browser":
            result = _offer_browser(bundle)
            if result:
                done[bundle.id] = result
            else:
                skipped[bundle.id] = {"reason": "declined"}
            continue

        existing = _already_present(bundle)
        if existing:
            print(f"• {bundle.title}: already available ({existing})")
            done[bundle.id] = {"via": "existing", "path": existing}
            _ensure_desktop_for_bundle(bundle, existing)
            continue

        portable = _find_portable(bundle)
        if portable:
            print(f"• {bundle.title}")
            print(f"  Found portable: {portable}")
            if _ask_yn("  Use this portable copy (symlink into ~/.local/bin)?"):
                try:
                    link = _link_portable(bundle, portable)
                    print(f"  Linked as {link}")
                    _ensure_desktop_for_bundle(bundle, portable)
                    done[bundle.id] = {"via": "portable", "path": str(portable)}
                except OSError as exc:
                    print(f"  Failed to link: {exc}")
                continue
            # declined portable — fall through

        if bundle.apt_packages and package_manager() == "apt":
            print(f"• {bundle.title}")
            print(f"  Install via apt: {', '.join(bundle.apt_packages)}")
            if _ask_yn("  Download/install from Debian packages now?"):
                if _apt_install(bundle.apt_packages):
                    done[bundle.id] = {"via": "apt", "packages": list(bundle.apt_packages)}
                    _ensure_desktop_for_bundle(bundle)
                else:
                    skipped[bundle.id] = {"reason": "apt_failed"}
            else:
                skipped.setdefault(bundle.id, {"reason": "declined"})
            continue

        if portable is None and not bundle.apt_packages:
            skipped[bundle.id] = {"reason": "unavailable"}
            continue

        if portable is None and bundle.id not in done:
            print(f"• {bundle.title}: no portable bundle found and apt unavailable — skipped")
            skipped[bundle.id] = {"reason": "unavailable"}

    state["done"] = done
    state["skipped"] = skipped
    _save_state(state)

    # Always refresh desktop icons for anything we know is installed
    for bundle in BUNDLES:
        if bundle.id not in done and not _already_present(bundle):
            continue
        hint = None
        flavor = None
        info = done.get(bundle.id)
        if isinstance(info, dict):
            if info.get("path"):
                hint = str(info["path"])
            flavor = info.get("flavor") if isinstance(info.get("flavor"), str) else None
        _ensure_desktop_for_bundle(bundle, hint, flavor=flavor)

    # Suite icons (Writer/Calc/Impress, ArtCraft, VLC, LLM setup, …) if installed
    try:
        from osagent.desktop_icons import sync_desktop_icons

        print("")
        print("• Desktop icons")
        sync_desktop_icons(quiet=False)
    except Exception as exc:
        print(f"  (desktop icon sync: {exc})")

    # Preferred apps for file types (LibreOffice vs ArtCraft, VLC, PhotoCraft)
    if fr.ask_defaults and (force or "defaults" not in done):
        print("")
        print("• Default apps for file types")
        print("  Office: LibreOffice or ArtCraft (WordCraft/GridCraft/DeckCraft)")
        print("  Photos: PhotoCraft (ArtCraft)  |  Sound & video: VLC")
        print("  PDF: Evince or PdfCraft")
        if _ask_yn("  Review / edit default apps now?"):
            try:
                from osagent.defaults_apps import interactive_setup

                interactive_setup()
                done["defaults"] = {"via": "wizard"}
            except Exception as exc:
                print(f"  Defaults setup failed: {exc}")
                skipped["defaults"] = {"reason": str(exc)}
        else:
            # Seed recommended defaults + apply MIME when tools exist
            try:
                from osagent.defaults_apps import apply_xdg_defaults, load_prefs, save_prefs

                prefs = load_prefs()
                save_prefs(prefs)
                apply_xdg_defaults(prefs)
                done["defaults"] = {"via": "seeded"}
                print("  Seeded recommended defaults (say 'edit default apps' anytime).")
            except Exception:
                skipped["defaults"] = {"reason": "declined"}
        state["done"] = done
        state["skipped"] = skipped
        _save_state(state)

    print("")
    print("First-run setup finished. (Re-run prompts later with: picosoul-agent --first-run)")
    print("Remove apps anytime: picosoul-remove-apps  (or: picosoul-agent --remove-apps)")
    print("Default apps anytime: say 'show default apps' / 'edit default apps'")
    print("  or run: picosoul-setup-defaults")
    if not _persistence_active():
        exists, _where = _persistence_volume_exists()
        if exists:
            print("Reminder: persistence exists — reboot → GRUB: PicoSoul (persistence)")
        else:
            print("Reminder: without a persistence partition, this setup resets on reboot.")
            print("  sudo picosoul-make-persistence /dev/sdX && sudo reboot")
    print("")


_READY_NAME = ".session_ready"


def is_picosoul_live() -> bool:
    """True on the PicoSoul live USB / live-boot session."""
    return Path("/run/live").exists() or Path("/lib/live/mount/medium").exists()


def _ready_marker_paths() -> list[Path]:
    paths: list[Path] = []
    for candidate in _state_candidates():
        paths.append(candidate / _READY_NAME)
        paths.append(candidate / STATE_NAME)
    return paths


def session_ready() -> bool:
    """True after first-boot Advanced setup has finished (or legacy first_run.json)."""
    if not is_picosoul_live() and os.name == "nt":
        return True
    if not is_picosoul_live():
        # Dev Linux: allow GUI without the live first-boot marker.
        if not Path("/var/lib/picosoul").exists():
            return True
    for path in _ready_marker_paths():
        try:
            if path.is_file():
                return True
        except OSError:
            continue
    return False


def mark_session_ready() -> None:
    """Record that first-boot Advanced setup completed; later boots may use the bar UI."""
    state = _load_state()
    state["complete"] = True
    try:
        _save_state(state)
    except Exception:
        pass
    payload = "1\n"
    written = 0
    targets: list[Path] = []
    for candidate in _state_candidates():
        targets.append(candidate / _READY_NAME)
    seen: set[str] = set()
    for path in targets:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        try:
            if not _writable_dir(path.parent):
                continue
            path.write_text(payload, encoding="utf-8")
            written += 1
        except OSError:
            continue
    if written == 0:
        try:
            fallback = Path.home() / ".config" / "picosoul" / _READY_NAME
            fallback.parent.mkdir(parents=True, exist_ok=True)
            fallback.write_text(payload, encoding="utf-8")
        except OSError:
            pass
