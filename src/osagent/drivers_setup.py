"""Offline USB driver .debs + online firmware apt installs (first-boot helper).

Scenario A — Wi‑Fi works: detect missing firmware from dmesg/lspci and offer
             `apt install` (consent; default No).
Scenario B — Wi‑Fi dead: scan `PicoSoul/drivers/*.deb` (and
             `/var/lib/picosoul/drivers/`) and offer `dpkg -i`.

State: /var/lib/picosoul/drivers_state.json (mirrored under USB PicoSoul/state/).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from osagent.tools.linux_exec import run_cmd, which

STATE_NAME = "drivers_state.json"

# dmesg / firmware path fragment → Debian Bookworm package
_FIRMWARE_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"iwlwifi|iwlmvm|Intel\(R\).*Wireless|AX2\d{2}", re.I), "firmware-iwlwifi"),
    (re.compile(r"rtl_nic/|rtl_bt/|rtw88|rtw89|rtl8xxx|Realtek.*[Ww]ireless|r8169", re.I), "firmware-realtek"),
    (re.compile(r"ath10k|ath11k|ath6kl|ath9k|ar\d{4}|Atheros|Qualcomm.*Atheros", re.I), "firmware-atheros"),
    (re.compile(r"brcmfmac|brcm/|cypress/|BCM\d{4}|Broadcom.*802\.11", re.I), "firmware-brcm80211"),
    (re.compile(r"mediatek|mt76|mt79|mt86|mt92", re.I), "firmware-misc-nonfree"),
    (re.compile(r"amdgpu|radeon/|vega|navi", re.I), "firmware-amd-graphics"),
    (re.compile(r"i915/|xe/.*firmware", re.I), "firmware-misc-nonfree"),
    (re.compile(r"firmware: failed to load|Direct firmware load.*failed", re.I), "firmware-misc-nonfree"),
)

# Already shipped on thin ISO — skip prompting
_ISO_FIRMWARE = frozenset(
    {
        "firmware-linux-free",
        "firmware-misc-nonfree",
        "firmware-amd-graphics",
        "firmware-iwlwifi",
        "firmware-realtek",
        "firmware-atheros",
        "firmware-brcm80211",
    }
)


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


def _sudo_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return []
    if which("sudo"):
        return ["sudo"]
    return []


def _state_paths() -> list[Path]:
    paths = [Path("/var/lib/picosoul") / STATE_NAME]
    home = Path.home() / ".config" / "picosoul" / STATE_NAME
    paths.append(home)
    for root in _driver_bundle_roots():
        # parent PicoSoul/ → state/
        parent = root.parent if root.name.lower() == "drivers" else root
        paths.append(parent / "state" / STATE_NAME)
    return paths


def _load_state() -> dict[str, Any]:
    for path in _state_paths():
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("installed_debs", [])
                data.setdefault("declined_debs", [])
                data.setdefault("installed_apt", [])
                data.setdefault("declined_apt", [])
                return data
        except (OSError, json.JSONDecodeError):
            continue
    return {
        "installed_debs": [],
        "declined_debs": [],
        "installed_apt": [],
        "declined_apt": [],
    }


def _save_state(state: dict[str, Any]) -> None:
    payload = json.dumps(state, indent=2) + "\n"
    for path in _state_paths():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(payload, encoding="utf-8")
        except OSError:
            continue


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _driver_bundle_roots() -> list[Path]:
    """Directories that may contain *.deb (read-only OK)."""
    found: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        try:
            key = str(p.resolve()) if p.exists() else str(p)
        except OSError:
            key = str(p)
        if key in seen:
            return
        if p.is_dir():
            seen.add(key)
            found.append(p)

    env = os.environ.get("PICOSOUL_DRIVERS_DIR", "").strip()
    if env:
        add(Path(env))
    add(Path("/var/lib/picosoul/drivers"))

    # Shallow scan of common removable mounts for PicoSoul/drivers or */drivers
    bases = [Path("/media"), Path("/mnt"), Path("/run/media"), Path("/run/live/medium")]
    for base in bases:
        if not base.is_dir():
            continue
        try:
            for dirpath, dirnames, _filenames in os.walk(base):
                rel = Path(dirpath).relative_to(base)
                depth = 0 if str(rel) == "." else len(rel.parts)
                if depth > 5:
                    dirnames[:] = []
                    continue
                low = Path(dirpath).name.lower()
                parent_low = Path(dirpath).parent.name.lower()
                if low == "drivers" and parent_low in {"picosoul", "media", "mnt", ""}:
                    add(Path(dirpath))
                elif low == "drivers":
                    # PicoSoul/drivers or Ventoy/drivers
                    add(Path(dirpath))
                if low == "picosoul":
                    add(Path(dirpath) / "drivers")
        except OSError:
            continue

    return found


def find_driver_debs() -> list[Path]:
    debs: list[Path] = []
    seen: set[str] = set()
    for root in _driver_bundle_roots():
        try:
            for path in sorted(root.glob("*.deb")):
                key = str(path.resolve()) if path.exists() else str(path)
                if key in seen:
                    continue
                seen.add(key)
                if path.is_file() and path.stat().st_size > 64:
                    debs.append(path)
        except OSError:
            continue
    return debs


def _package_installed(name: str) -> bool:
    code, out, _ = run_cmd(["dpkg-query", "-W", "-f=${Status}", name], timeout=15)
    return code == 0 and "install ok installed" in (out or "")


def _install_debs(debs: list[Path]) -> bool:
    prefix = _sudo_prefix()
    argv = prefix + ["dpkg", "-i", "--force-confold"] + [str(p) for p in debs]
    print(f"  Installing {len(debs)} package(s)…")
    # Inherit TTY for apt/dpkg noise when possible
    import subprocess

    try:
        completed = subprocess.run(argv, timeout=600, check=False)
        code = int(completed.returncode)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        print(f"  dpkg failed: {exc}")
        return False
    if code != 0:
        # Fix deps if network happens to work
        fix = prefix + ["apt-get", "install", "-f", "-y"]
        run_cmd(fix, timeout=300)
        completed = subprocess.run(argv, timeout=600, check=False)
        code = int(completed.returncode)
    if code != 0:
        print("  dpkg reported errors — see messages above.")
        return False
    return True


def _apt_install(packages: list[str]) -> bool:
    prefix = _sudo_prefix()
    import subprocess

    update = prefix + ["apt-get", "update"]
    install = prefix + [
        "apt-get",
        "install",
        "-y",
        "--no-install-recommends",
        *packages,
    ]
    print("  apt-get update…")
    subprocess.run(update, timeout=300, check=False)
    print(f"  apt-get install {' '.join(packages)}…")
    completed = subprocess.run(install, timeout=600, check=False)
    return int(completed.returncode) == 0


def offer_offline_driver_install(*, force: bool = False) -> bool:
    """
    Install .deb files from PicoSoul/drivers/ (USB) or /var/lib/picosoul/drivers/.
    Returns True if anything was installed.
    """
    if os.name == "nt":
        return False
    debs = find_driver_debs()
    if not debs:
        return False

    state = _load_state()
    installed_hashes = set(state.get("installed_debs") or [])
    declined = set(state.get("declined_debs") or [])

    pending: list[Path] = []
    for deb in debs:
        try:
            digest = _file_sha256(deb)
        except OSError:
            continue
        if not force and digest in installed_hashes:
            continue
        if not force and digest in declined:
            continue
        pending.append(deb)

    if not pending:
        return False

    print("")
    print("━━ Offline drivers (USB) ━━")
    print("Found driver packages next to the ISO / under PicoSoul/drivers/:")
    for deb in pending:
        print(f"  • {deb.name}  ({deb.stat().st_size // 1024} KiB)")
        print(f"    {deb}")
    print("These install without internet (useful when Wi‑Fi firmware is missing).")
    if not _ask_yn("Install these packages now?"):
        for deb in pending:
            try:
                declined.add(_file_sha256(deb))
            except OSError:
                pass
        state["declined_debs"] = sorted(declined)
        _save_state(state)
        print("  Skipped. Place .deb files in PicoSoul/drivers/ and re-run:")
        print("    picosoul-agent --first-run")
        return False

    ok = _install_debs(pending)
    if ok:
        for deb in pending:
            try:
                installed_hashes.add(_file_sha256(deb))
            except OSError:
                pass
        state["installed_debs"] = sorted(installed_hashes)
        _save_state(state)
        print("  Offline drivers installed. If this was Wi‑Fi firmware, reconnect or reboot.")
        # Soft-reload modules best-effort
        run_cmd(["sudo", "udevadm", "trigger"], timeout=15)
        return True
    return False


def _collect_probe_text() -> str:
    chunks: list[str] = []
    code, out, err = run_cmd(["dmesg", "-T"], timeout=20)
    if out:
        chunks.append(out[-120000:])
    elif err:
        # permission — try sudo
        code2, out2, _ = run_cmd(["sudo", "-n", "dmesg", "-T"], timeout=20)
        if out2:
            chunks.append(out2[-120000:])
    for argv in (
        ["lspci", "-nnk"],
        ["lsusb"],
        ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
    ):
        if not which(argv[0]):
            continue
        _, o, _ = run_cmd(argv, timeout=20)
        if o:
            chunks.append(o)
    return "\n".join(chunks)


def _wifi_looks_missing(probe: str) -> bool:
    if which("nmcli"):
        _, out, _ = run_cmd(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
            timeout=15,
        )
        for ln in (out or "").splitlines():
            parts = ln.split(":")
            if len(parts) >= 2 and parts[1] == "wifi":
                return False
    # No wifi device — or firmware errors mentioning wlan
    if re.search(r"wlan|802\.11|Wireless|Wi-?Fi", probe, re.I):
        if re.search(r"firmware.*(fail|not found|error)|Direct firmware load", probe, re.I):
            return True
    # lspci wireless but no nmcli wifi device
    if re.search(r"Network controller|Wireless controller", probe, re.I) and not re.search(
        r":wifi:", probe
    ):
        # nmcli dump may not include :wifi: if none
        if which("nmcli"):
            _, out, _ = run_cmd(["nmcli", "-t", "-f", "TYPE", "device"], timeout=10)
            if out and "wifi" not in out.splitlines() and "wifi" not in out:
                return True
    return False


def suggest_firmware_packages(probe: str | None = None) -> list[str]:
    """Curated package suggestions from dmesg/lspci text."""
    text = probe if probe is not None else _collect_probe_text()
    found: list[str] = []
    seen: set[str] = set()
    for pattern, pkg in _FIRMWARE_HINTS:
        if pattern.search(text):
            if pkg not in seen:
                seen.add(pkg)
                found.append(pkg)
    # If Wi‑Fi missing entirely, prefer common firmware packs not already installed
    if _wifi_looks_missing(text):
        for pkg in (
            "firmware-iwlwifi",
            "firmware-realtek",
            "firmware-misc-nonfree",
            "firmware-brcm80211",
            "firmware-atheros",
        ):
            if pkg not in seen:
                seen.add(pkg)
                found.append(pkg)
    # Drop ones already installed
    return [p for p in found if not _package_installed(p)]


def print_offline_driver_help() -> None:
    """When offline and Wi‑Fi broken — tell user what to copy onto the USB."""
    probe = _collect_probe_text()
    pkgs = suggest_firmware_packages(probe)
    print("")
    print("━━ Hardware / drivers (offline) ━━")
    print("No usable network yet. If Wi‑Fi hardware needs firmware:")
    print("  1) On another PC, download Debian Bookworm .deb packages, e.g.:")
    if pkgs:
        for p in pkgs[:8]:
            print(f"       {p}")
        print("     https://packages.debian.org/bookworm/firmware-iwlwifi  (example)")
    else:
        print("       firmware-iwlwifi / firmware-realtek / firmware-misc-nonfree")
    print("  2) Copy the .deb files onto the Ventoy USB:")
    print("       PicoSoul/drivers/*.deb")
    print("  3) Reboot PicoSoul — the agent will offer to install them.")
    # Short probe excerpt for support
    fails = [
        ln.strip()
        for ln in probe.splitlines()
        if re.search(r"firmware|wlan|Wireless|Network controller", ln, re.I)
    ]
    if fails:
        print("  Probe hints:")
        for ln in fails[-8:]:
            print(f"    {ln[:120]}")


def offer_online_firmware_install(*, force: bool = False) -> bool:
    """
    If online: detect likely missing firmware and offer apt install.
    Returns True if packages were installed.
    """
    if os.name == "nt":
        return False
    if not which("apt-get"):
        return False

    # Require real HTTPS (getent alone is not enough — stale DNS / IP lookups)
    code, _, _ = run_cmd(
        [
            "curl",
            "-fsSIL",
            "--connect-timeout",
            "4",
            "--max-time",
            "8",
            "-o",
            "/dev/null",
            "https://deb.debian.org/",
        ],
        timeout=15,
    )
    if code != 0:
        code2, _, _ = run_cmd(
            [
                "curl",
                "-fsSIL",
                "--connect-timeout",
                "4",
                "--max-time",
                "8",
                "-o",
                "/dev/null",
                "https://github.com/",
            ],
            timeout=15,
        )
        if code2 != 0:
            return False

    probe = _collect_probe_text()
    pkgs = suggest_firmware_packages(probe)
    if not pkgs:
        return False

    state = _load_state()
    declined = set(state.get("declined_apt") or [])
    installed = set(state.get("installed_apt") or [])
    pending = []
    for p in pkgs:
        if not force and p in declined:
            continue
        if not force and p in installed:
            continue
        # ISO already has many firmware packs; still suggest if dpkg says missing
        pending.append(p)
    if not pending:
        return False

    print("")
    print("━━ Firmware / drivers (online) ━━")
    print("Hardware probe suggests these Debian packages may help:")
    for p in pending:
        print(f"  • {p}")
    if not _ask_yn("Download and install with apt now? (needs persistence to keep them)"):
        declined.update(pending)
        state["declined_apt"] = sorted(declined)
        _save_state(state)
        print("  Skipped.")
        return False

    ok = _apt_install(pending)
    if ok:
        installed.update(pending)
        state["installed_apt"] = sorted(installed)
        _save_state(state)
        print("  Installed. Reboot if Wi‑Fi/GPU still misbehaves.")
        return True
    print("  apt install failed (check network / persistence / disk space).")
    return False


def run_driver_setup(*, force: bool = False, online: bool | None = None) -> None:
    """
    Orchestrate offline then (optionally) online driver setup.
    online=None → auto-detect connectivity for the apt path.
    """
    offer_offline_driver_install(force=force)
    if online is False:
        return
    if online is True:
        offer_online_firmware_install(force=force)
        return
    # auto — HTTPS, not getent (avoids false "online" after persistence reboot)
    code, _, _ = run_cmd(
        [
            "curl",
            "-fsSIL",
            "--connect-timeout",
            "4",
            "--max-time",
            "8",
            "-o",
            "/dev/null",
            "https://deb.debian.org/",
        ],
        timeout=15,
    )
    if code == 0:
        offer_online_firmware_install(force=force)
    else:
        probe = _collect_probe_text()
        if _wifi_looks_missing(probe) or suggest_firmware_packages(probe):
            print_offline_driver_help()
