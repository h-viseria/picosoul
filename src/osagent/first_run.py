"""Deterministic first-run setup (no LLM): browser / office / PDF.

Order per app:
  1) Already on PATH → skip
  2) Portable on USB / persistence (AppImage or Firefox tarball) → offer link
  3) apt packages → offer install (Linux + apt only)

Default answer is No for every prompt. State is saved so we do not re-ask
completed/skipped items unless --first-run is passed.
"""

from __future__ import annotations

import getpass
import json
import os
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
from osagent.tools.linux_exec import package_manager, run_cmd, which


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
        title="Firefox browser",
        check_bins=("firefox", "firefox-esr"),
        apt_packages=("firefox-esr",),
        link_name="firefox",
        portable_name_contains=("firefox",),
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


def _state_path() -> Path:
    """Prefer a user-writable location (live user cannot write /var/lib by default)."""
    candidates: list[Path] = []
    env = os.environ.get("PICOSOUL_STATE_DIR", "").strip()
    if env:
        candidates.append(Path(env))
    candidates.append(Path.home() / ".config" / "picosoul")
    candidates.append(Path("/var/lib/picosoul"))
    candidates.append(config_dir())
    for candidate in candidates:
        if _writable_dir(candidate):
            return candidate / STATE_NAME
    # Last resort — may still fail; caller prints the error
    return Path.home() / ".config" / "picosoul" / STATE_NAME


def _load_state() -> dict[str, Any]:
    path = _state_path()
    if not path.is_file():
        return {"done": {}, "skipped": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("done", {})
            data.setdefault("skipped", {})
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"done": {}, "skipped": {}}


def _save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"  (could not save first-run state: {exc})", file=sys.stderr)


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


def _apt_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


def _network_ready() -> bool:
    """DNS must resolve a public host before apt / downloads can work."""
    for host in ("deb.debian.org", "dns.google", "1.1.1.1"):
        code, _, _ = run_cmd(["getent", "hosts", host], timeout=8)
        if code == 0:
            return True
    code2, _, _ = run_cmd(
        ["curl", "-sI", "--max-time", "8", "https://deb.debian.org/"],
        timeout=15,
    )
    return code2 == 0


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
    If offline, offer to connect Wi‑Fi via nmcli (list → pick → password).
    Returns True when network/DNS looks usable.
    """
    if _network_ready():
        return True
    if not which("nmcli"):
        print("No network, and nmcli is not available (install NetworkManager).")
        print("Tip: use the desktop network applet, or run: nmtui")
        return False

    print("")
    print("━━ Network ━━")
    print("No internet/DNS yet. Apps and the AI model need a connection.")
    if not _ask_yn("Connect to Wi‑Fi now?"):
        print("OK — connect later via the network icon, or: nmtui")
        print("     then re-run setup with: picosoul-agent --first-run")
        return False

    print("  Scanning for networks…")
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
    prefix = _apt_prefix()
    print("  Running apt-get update…")
    code, out, err = run_cmd([*prefix, "apt-get", "update"], timeout=300)
    if code != 0:
        msg = (err or out)[:500]
        print(f"  apt-get update failed: {msg}")
        if "Temporary failure resolving" in msg or "could not resolve" in msg.lower():
            _hint_connect_network()
        return False
    print(f"  Installing: {' '.join(packages)}")
    code, out, err = run_cmd(
        [*prefix, "apt-get", "install", "-y", "--", *packages],
        timeout=600,
    )
    if code != 0:
        msg = (err or out)[:800]
        print(f"  apt install failed: {msg}")
        if "Temporary failure resolving" in msg:
            _hint_connect_network()
        return False
    print("  Installed.")
    return True


def _bundle_enabled(bundle: BundleOffer, fr: FirstRunConfig) -> bool:
    if bundle.id == "browser":
        return fr.ask_browser
    if bundle.id == "office":
        return fr.ask_office
    if bundle.id == "pdf":
        return fr.ask_pdf
    return True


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
    print("Optional apps — default is No. Portable USB bundles are preferred over apt.")
    if not _network_ready():
        print("Network/DNS not ready — apt installs will be skipped until you connect Wi‑Fi.")
    print("")

    for bundle in BUNDLES:
        if not _bundle_enabled(bundle, fr):
            continue
        if not force and (bundle.id in done or bundle.id in skipped):
            continue

        existing = _already_present(bundle)
        if existing:
            print(f"• {bundle.title}: already available ({existing})")
            done[bundle.id] = {"via": "existing", "path": existing}
            continue

        portable = _find_portable(bundle)
        if portable:
            print(f"• {bundle.title}")
            print(f"  Found portable: {portable}")
            if _ask_yn("  Use this portable copy (symlink into ~/.local/bin)?"):
                try:
                    link = _link_portable(bundle, portable)
                    print(f"  Linked as {link}")
                    done[bundle.id] = {"via": "portable", "path": str(portable)}
                except OSError as exc:
                    print(f"  Failed to link: {exc}")
                continue
            # declined portable — fall through to apt offer

        if bundle.apt_packages and package_manager() == "apt":
            print(f"• {bundle.title}")
            print(f"  Install via apt: {', '.join(bundle.apt_packages)}")
            if _ask_yn("  Download/install from Debian packages now?"):
                if _apt_install(bundle.apt_packages):
                    done[bundle.id] = {"via": "apt", "packages": list(bundle.apt_packages)}
                else:
                    skipped[bundle.id] = {"reason": "apt_failed"}
            else:
                skipped[bundle.id] = {"reason": "declined"}
            continue

        if portable is None and not bundle.apt_packages:
            skipped[bundle.id] = {"reason": "unavailable"}
            continue

        if portable is None:
            print(f"• {bundle.title}: no portable bundle found and apt unavailable — skipped")
            skipped[bundle.id] = {"reason": "unavailable"}

    state["done"] = done
    state["skipped"] = skipped
    _save_state(state)
    print("")
    print("First-run setup finished. (Re-run prompts later with: picosoul-agent --first-run)")
    print("")
