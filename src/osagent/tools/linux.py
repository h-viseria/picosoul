"""Linux sysadmin / desktop tools (Debian, Ubuntu, antiX, WSL)."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from osagent.tools.base import ConfirmLevel, Tool, ToolResult
from osagent.tools.linux_exec import (
    has_systemd,
    package_manager,
    result_from_cmd,
    run_cmd,
    which,
)


def build_tools() -> list[Tool]:
    return [
        # --- Shell escape hatch ---
        Tool(
            id="linux.shell.run",
            description=(
                "Run a bash command when no specialized tool fits. Prefer catalog "
                "tools first. Pass full command + short rationale. Write/delete/"
                "service changes require confirmation; dangerous patterns are blocked. "
                "Do NOT curl/wget/grep websites for live facts or prices — use web.fetch. "
                "Launch desktop apps with app.launch (detached), not a shell command."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash one-liner"},
                    "rationale": {"type": "string"},
                    "timeout_sec": {"type": "integer", "default": 90},
                },
                "required": ["command"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_shell_run,
            platforms=("linux",),
        ),
        # --- System status ---
        Tool(
            id="linux.system.info",
            description="OS name, kernel, arch, hostname, uptime summary.",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_system_info,
            platforms=("linux",),
        ),
        Tool(
            id="linux.system.hardware_report",
            description=(
                "Windows-style system information: CPU, RAM, GPU, disks, "
                "motherboard/product, and OS summary. Use for 'system info', "
                "'hardware details', 'about this PC', 'my specs'."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_hardware_report,
            platforms=("linux",),
        ),
        Tool(
            id="linux.system.home",
            description=(
                "Show the current user's home folder. On WSL also reports the "
                "Windows profile path under /mnt/c/Users when available."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_home_folder,
            platforms=("linux",),
        ),
        Tool(
            id="linux.system.uptime",
            description="System uptime and load averages.",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_uptime,
            platforms=("linux",),
        ),
        Tool(
            id="linux.disk.free",
            description="Disk free space (df -h) for mounted filesystems.",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_disk_free,
            platforms=("linux",),
        ),
        Tool(
            id="linux.memory.status",
            description="RAM and swap usage (free -h).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_memory,
            platforms=("linux",),
        ),
        Tool(
            id="linux.cpu.info",
            description="CPU model and core count from /proc/cpuinfo / nproc.",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_cpu_info,
            platforms=("linux",),
        ),
        # --- Packages (apt-first; Debian/antiX/Ubuntu/WSL) ---
        Tool(
            id="linux.packages.search",
            description="Search apt packages by name/keyword (apt-cache search).",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 30},
                },
                "required": ["query"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_pkg_search,
            platforms=("linux",),
        ),
        Tool(
            id="linux.packages.list_installed",
            description="List installed packages; optional name filter.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Substring filter"},
                    "limit": {"type": "integer", "default": 40},
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_pkg_list,
            platforms=("linux",),
        ),
        Tool(
            id="linux.packages.show",
            description="Show details for one package (apt-cache show / dpkg -s).",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_pkg_show,
            platforms=("linux",),
        ),
        Tool(
            id="linux.packages.install",
            description=(
                "Install app/package(s). On failure runs debug_loop "
                "(space/logs/dpkg/locks) then retries. Aliases: libreoffice/office. "
                "Special: picosurf → GitHub .deb + WebKitGTK; "
                "goose / goose-cli → GitHub release tarball → ~/.local/bin/goose."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "packages": {
                        "type": "string",
                        "description": "Space-separated package names (e.g. libreoffice)",
                    },
                    "max_tries": {
                        "type": "integer",
                        "description": "Install + debug budget (1–10, default 10)",
                        "default": 10,
                    },
                    "update_first": {
                        "type": "boolean",
                        "description": "Run apt-get update before install (default true)",
                        "default": True,
                    },
                },
                "required": ["packages"],
            },
            confirm=ConfirmLevel.ASK,
            handler=_pkg_install,
            platforms=("linux",),
        ),
        Tool(
            id="linux.packages.remove",
            description=(
                "Uninstall package(s) via apt remove. On failure runs debug_loop "
                "then retries. Optional purge=true. "
                "Special: picosurf, goose/goose-cli (CLI binary; purge drops ~/.config/goose)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "packages": {"type": "string"},
                    "purge": {
                        "type": "boolean",
                        "description": "apt purge instead of remove",
                        "default": False,
                    },
                },
                "required": ["packages"],
            },
            confirm=ConfirmLevel.DESTRUCTIVE,
            handler=_pkg_remove,
            platforms=("linux",),
        ),
        Tool(
            id="linux.packages.update",
            description="Refresh package indexes (apt-get update).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.ASK,
            handler=_pkg_update,
            platforms=("linux",),
        ),
        # --- Services ---
        Tool(
            id="linux.service.status",
            description="Status of a service (systemctl or service).",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_svc_status,
            platforms=("linux",),
        ),
        Tool(
            id="linux.service.list",
            description="List services (systemd units or /etc/init.d).",
            parameters={
                "type": "object",
                "properties": {
                    "running_only": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "default": 50},
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_svc_list,
            platforms=("linux",),
        ),
        Tool(
            id="linux.service.start",
            description="Start a service.",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            confirm=ConfirmLevel.ASK,
            handler=lambda a: _svc_action(a, "start"),
            platforms=("linux",),
        ),
        Tool(
            id="linux.service.stop",
            description="Stop a service.",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            confirm=ConfirmLevel.ASK,
            handler=lambda a: _svc_action(a, "stop"),
            platforms=("linux",),
        ),
        Tool(
            id="linux.service.restart",
            description="Restart a service.",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            confirm=ConfirmLevel.ASK,
            handler=lambda a: _svc_action(a, "restart"),
            platforms=("linux",),
        ),
        # --- Processes ---
        Tool(
            id="linux.process.list",
            description="List processes (ps); optional name filter.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 40},
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_proc_list,
            platforms=("linux",),
        ),
        Tool(
            id="linux.process.kill",
            description="Send signal to a PID (default SIGTERM).",
            parameters={
                "type": "object",
                "properties": {
                    "pid": {"type": "integer"},
                    "signal": {"type": "string", "default": "TERM"},
                },
                "required": ["pid"],
            },
            confirm=ConfirmLevel.DESTRUCTIVE,
            handler=_proc_kill,
            platforms=("linux",),
        ),
        # --- Network ---
        Tool(
            id="linux.network.interfaces",
            description="List network interfaces and addresses (ip -br a).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_net_ifaces,
            platforms=("linux",),
        ),
        Tool(
            id="linux.network.routes",
            description="Show routing table (ip route).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_net_routes,
            platforms=("linux",),
        ),
        Tool(
            id="linux.network.listening",
            description="Listening TCP/UDP ports (ss -tulpn).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_net_listening,
            platforms=("linux",),
        ),
        Tool(
            id="linux.network.ping",
            description="Ping a host (count-limited).",
            parameters={
                "type": "object",
                "properties": {
                    "host": {"type": "string"},
                    "count": {"type": "integer", "default": 3},
                },
                "required": ["host"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_net_ping,
            platforms=("linux",),
        ),
        Tool(
            id="linux.network.dns_lookup",
            description="Resolve a hostname (getent hosts / dig).",
            parameters={
                "type": "object",
                "properties": {"host": {"type": "string"}},
                "required": ["host"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_net_dns,
            platforms=("linux",),
        ),
        Tool(
            id="linux.network.wifi_list",
            description="Scan and list nearby Wi‑Fi networks (nmcli).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_net_wifi_list,
            platforms=("linux",),
        ),
        Tool(
            id="linux.network.wifi_connect",
            description="Connect to a Wi‑Fi SSID via nmcli (password optional for open networks).",
            parameters={
                "type": "object",
                "properties": {
                    "ssid": {"type": "string"},
                    "password": {"type": "string"},
                },
                "required": ["ssid"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_net_wifi_connect,
            platforms=("linux",),
        ),
        Tool(
            id="linux.bluetooth.list",
            description=(
                "List Bluetooth adapters and paired/connected devices via bluetoothctl. "
                "Often unavailable in WSL (no BT passthrough)."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_bluetooth_list,
            platforms=("linux",),
        ),
        # --- Printers (CUPS) ---
        Tool(
            id="linux.printers.list",
            description="List CUPS printers (lpstat). Use for 'list printers'.",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_printers_list,
            platforms=("linux",),
        ),
        Tool(
            id="linux.printers.default",
            description="Show the default CUPS printer (lpstat -d).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_printers_default,
            platforms=("linux",),
        ),
        # --- Battery / power ---
        Tool(
            id="linux.battery.status",
            description="Laptop battery percent/status from sysfs (/sys/class/power_supply).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_battery_status,
            platforms=("linux",),
        ),
        # --- Display / brightness ---
        Tool(
            id="linux.display.info",
            description="Current display resolution(s) via xrandr (X11).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_display_info,
            platforms=("linux",),
        ),
        Tool(
            id="linux.display.get_brightness",
            description="Get backlight brightness percent (brightnessctl or sysfs).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_get_brightness,
            platforms=("linux",),
        ),
        Tool(
            id="linux.display.set_brightness",
            description="Set backlight brightness 0-100 (brightnessctl or sysfs).",
            parameters={
                "type": "object",
                "properties": {"percent": {"type": "integer"}},
                "required": ["percent"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_set_brightness,
            platforms=("linux",),
        ),
        Tool(
            id="linux.display.get_contrast",
            description=(
                "Report OS accessibility contrast (GNOME high-contrast) when available. "
                "Physical monitor contrast is usually not readable."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_get_contrast,
            platforms=("linux",),
        ),
        # --- Volume (PipeWire wpctl → pactl → amixer) ---
        Tool(
            id="linux.volume.get",
            description="Get default sink volume percent (wpctl/pactl/amixer).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_volume_get,
            platforms=("linux",),
        ),
        Tool(
            id="linux.volume.set_percent",
            description="Set default sink volume 0-100 (wpctl/pactl/amixer).",
            parameters={
                "type": "object",
                "properties": {"percent": {"type": "integer"}},
                "required": ["percent"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_volume_set,
            platforms=("linux",),
        ),
        Tool(
            id="linux.volume.adjust",
            description="Adjust default sink volume by a relative delta (e.g. +10 / -15).",
            parameters={
                "type": "object",
                "properties": {"delta": {"type": "integer"}},
                "required": ["delta"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_volume_adjust,
            platforms=("linux",),
        ),
        Tool(
            id="linux.volume.mute",
            description="Mute or unmute the default sink (muted=true/false).",
            parameters={
                "type": "object",
                "properties": {"muted": {"type": "boolean"}},
                "required": ["muted"],
            },
            confirm=ConfirmLevel.NONE,
            handler=_volume_mute,
            platforms=("linux",),
        ),
        Tool(
            id="linux.volume.reset",
            description="Unmute and set default sink volume to a percent (default 50).",
            parameters={
                "type": "object",
                "properties": {"percent": {"type": "integer", "default": 50}},
            },
            confirm=ConfirmLevel.NONE,
            handler=_volume_reset,
            platforms=("linux",),
        ),
        # --- Logs / users ---
        Tool(
            id="linux.logs.tail",
            description=(
                "Tail a log file or journalctl -u <unit>. "
                "path= for file, unit= for systemd journal."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "unit": {"type": "string"},
                    "lines": {"type": "integer", "default": 80},
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_logs_tail,
            platforms=("linux",),
        ),
        Tool(
            id="linux.users.list",
            description="List local login users (getent passwd, UID>=1000 + root).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_users_list,
            platforms=("linux",),
        ),
        Tool(
            id="linux.users.who",
            description="Who is logged in (who / w).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_users_who,
            platforms=("linux",),
        ),
        # --- Desktop helpers (best-effort in WSL) ---
        Tool(
            id="linux.settings.open",
            description=(
                "Open PicoSoul Settings on the live desktop, or gnome/kde/xfce "
                "settings elsewhere. Often unavailable in WSL."
            ),
            parameters={
                "type": "object",
                "properties": {"panel": {"type": "string"}},
            },
            confirm=ConfirmLevel.NONE,
            handler=_open_settings,
            platforms=("linux",),
        ),
        Tool(
            id="linux.display.set_resolution",
            description="Set resolution via xrandr (X11). Skip on headless WSL.",
            parameters={
                "type": "object",
                "properties": {
                    "output": {"type": "string"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                },
                "required": ["width", "height"],
            },
            confirm=ConfirmLevel.ASK,
            handler=_set_resolution,
            platforms=("linux",),
        ),
        Tool(
            id="linux.app.list_desktop",
            description="List .desktop applications under /usr/share/applications.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 40},
                },
            },
            confirm=ConfirmLevel.NONE,
            handler=_list_desktop_apps,
            platforms=("linux",),
        ),
    ]


# ----- helpers -----

_SAFE_PKG = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.+_-]*$")


def _split_packages(raw: str) -> list[str] | ToolResult:
    parts = [p for p in re.split(r"[\s,]+", (raw or "").strip()) if p]
    if not parts:
        return ToolResult(ok=False, message="No package names given")
    # Collapse friendly names → special ids before validation
    joined = " ".join(parts)
    joined = re.sub(r"\bpico\s*[-_]?\s*surf\b", "picosurf", joined, flags=re.I)
    joined = re.sub(
        r"\b(?:block[-_\s]+)?goose(?:\s+cli|\s*-?\s*cli)?\b",
        "goose",
        joined,
        flags=re.I,
    )
    parts = [p for p in re.split(r"[\s,]+", joined.strip()) if p]
    for p in parts:
        if not _SAFE_PKG.match(p) or p.startswith("-"):
            return ToolResult(ok=False, message=f"Invalid package name: {p}")
    return parts


def _partition_special_apps(
    pkgs: list[str],
) -> tuple[set[str], list[str]]:
    """
    Split user package tokens into special removers vs plain apt.

    Special ids: picosurf, goose/goose-cli, brave, firefox (friendly / non-apt).
    """
    special: set[str] = set()
    rest: list[str] = []
    for p in pkgs:
        key = p.lower().replace("_", "-")
        flat = key.replace("-", "")
        if flat == "picosurf" or key == "pico-surf":
            special.add("picosurf")
        elif flat in {"goose", "goosecli", "blockgoose", "blockgoosecli"} or key in {
            "goose-cli",
            "block-goose",
            "block-goose-cli",
        }:
            special.add("goose")
        elif key in {"brave", "brave-browser"}:
            special.add("brave")
        elif key in {"firefox", "firefox-esr"}:
            special.add("firefox")
        else:
            rest.append(p)
    return special, rest


def _partition_picosurf(pkgs: list[str]) -> tuple[bool, list[str]]:
    """Return (wants_picosurf, remaining_apt_packages)."""
    special, rest = _partition_special_apps(pkgs)
    return "picosurf" in special, rest


def _apt_prefix() -> list[str]:
    # Prefer sudo when available and not already root
    if os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


def _shell_run(args: dict) -> ToolResult:
    from osagent.tools.shell_safe import is_web_fact_scrape, validate_bash

    command = str(args.get("command") or "").strip()
    rationale = str(args.get("rationale") or "").strip()
    if is_web_fact_scrape(command, rationale):
        return ToolResult(
            ok=False,
            message=(
                "Blocked: do not scrape the web with curl/wget/grep. "
                'Call web.fetch with query= (e.g. {"query":"24K gold rate per gram AED"}) '
                "so the LLM can answer from fetched text."
            ),
            data={"command": command, "redirect": "web.fetch", "query": rationale or None},
        )
    allowed, message, needs_confirm = validate_bash(command)
    if not allowed:
        return ToolResult(ok=False, message=message, data={"command": command})
    if needs_confirm:
        print(f"\nProposed bash (writes/changes state):\n  {command}")
        if rationale:
            print(f"  reason: {rationale}")
        try:
            answer = input("Run this command? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return ToolResult(ok=False, message="Cancelled by user.")
        if answer not in {"y", "yes"}:
            return ToolResult(ok=False, message="Cancelled by user.")
    from osagent.tools.linux_launch import maybe_launch_gui_shell

    gui = maybe_launch_gui_shell(command)
    if gui is not None:
        return gui
    timeout = max(5, min(int(args.get("timeout_sec") or 90), 600))
    code, out, err = run_cmd(
        ["bash", "-lc", command],
        timeout=timeout,
        env={"DEBIAN_FRONTEND": "noninteractive"},
    )
    prefix = f"({rationale}) " if rationale else ""
    if code == 0:
        return ToolResult(
            ok=True,
            message=prefix + (out[:4000] if out else "OK"),
            data={"exit_code": code, "stdout": out, "stderr": err, "command": command},
        )
    return ToolResult(
        ok=False,
        message=prefix + (err or out or f"exit {code}")[:4000],
        data={"exit_code": code, "stdout": out, "stderr": err, "command": command},
    )


def _system_info(_args: dict) -> ToolResult:
    host = Path("/etc/hostname").read_text(encoding="utf-8").strip() if Path("/etc/hostname").is_file() else ""
    pretty = ""
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        for line in os_release.read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                pretty = line.split("=", 1)[1].strip().strip('"')
    code, uname, _ = run_cmd(["uname", "-a"], timeout=5)
    code2, up, _ = run_cmd(["uptime", "-p"], timeout=5)
    home = str(Path.home())
    msg = (
        f"{pretty or 'Linux'} | host={host or '?'} | home={home} | "
        f"{uname} | {up or ''}"
    ).strip()
    return ToolResult(
        ok=True,
        message=msg,
        data={
            "pretty": pretty,
            "hostname": host,
            "home": home,
            "uname": uname,
            "uptime": up,
        },
    )


def _read_sysfs(path: str) -> str:
    try:
        p = Path(path)
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return ""


def _meminfo_kb(key: str) -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith(key + ":"):
                parts = line.split()
                return int(parts[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def _hardware_report(_args: dict) -> ToolResult:
    """CPU / RAM / GPU / disks / machine — akin to Windows System Information."""
    # --- OS / machine ---
    pretty = ""
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        for line in os_release.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("PRETTY_NAME="):
                pretty = line.split("=", 1)[1].strip().strip('"')
                break
    host = _read_sysfs("/etc/hostname")
    if not host and Path("/etc/hostname").is_file():
        try:
            host = Path("/etc/hostname").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            host = ""
    _, uname, _ = run_cmd(["uname", "-rm"], timeout=5)
    _, uptime, _ = run_cmd(["uptime", "-p"], timeout=5)
    vendor = _read_sysfs("/sys/class/dmi/id/sys_vendor")
    product = _read_sysfs("/sys/class/dmi/id/product_name")
    board = _read_sysfs("/sys/class/dmi/id/board_name")
    bios = _read_sysfs("/sys/class/dmi/id/bios_version")

    # --- CPU ---
    cpu_model = ""
    cpu_cores_logical = 0
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name") and not cpu_model:
                cpu_model = line.split(":", 1)[1].strip()
            if line.startswith("processor"):
                cpu_cores_logical += 1
    except OSError:
        pass
    _, nproc, _ = run_cmd(["nproc"], timeout=5)
    if nproc.strip().isdigit():
        cpu_cores_logical = int(nproc.strip())
    load = ""
    try:
        load = " ".join(Path("/proc/loadavg").read_text(encoding="utf-8").split()[:3])
    except OSError:
        pass

    # --- RAM ---
    mem_total = _meminfo_kb("MemTotal")
    mem_avail = _meminfo_kb("MemAvailable") or _meminfo_kb("MemFree")
    swap_total = _meminfo_kb("SwapTotal")
    swap_free = _meminfo_kb("SwapFree")

    def _gib(kb: int | None) -> str:
        if kb is None:
            return "?"
        return f"{kb / (1024 * 1024):.1f} GB"

    ram_line = f"{_gib(mem_avail)} available / {_gib(mem_total)} total"
    if swap_total and swap_total > 0:
        ram_line += f"  |  swap {_gib(swap_free)} free / {_gib(swap_total)}"

    # --- GPU ---
    gpus: list[str] = []
    code, lspci, _ = run_cmd(["lspci"], timeout=10)
    if code == 0 and lspci:
        for ln in lspci.splitlines():
            low = ln.lower()
            if any(k in low for k in ("vga", "3d", "display")):
                # "00:02.0 VGA compatible controller: Intel ..."
                gpus.append(ln.split(":", 2)[-1].strip() if ln.count(":") >= 2 else ln.strip())
    if not gpus:
        # Fallback: DRM card names
        drm = Path("/sys/class/drm")
        if drm.is_dir():
            try:
                for card in sorted(drm.glob("card[0-9]")):
                    if not card.name.startswith("card") or "-" in card.name:
                        continue
                    for cand in (
                        card / "device" / "label",
                        card / "device" / "vendor",
                    ):
                        pass
                    uevent = card / "device" / "uevent"
                    driver = ""
                    if uevent.is_file():
                        for ul in uevent.read_text(encoding="utf-8", errors="replace").splitlines():
                            if ul.startswith("DRIVER="):
                                driver = ul.split("=", 1)[1]
                    gpus.append(f"{card.name}" + (f" ({driver})" if driver else ""))
            except OSError:
                pass
    gpu_line = "; ".join(gpus) if gpus else "not detected (no lspci / DRM)"

    # --- Disks ---
    disks: list[str] = []
    code, lsblk, _ = run_cmd(
        ["lsblk", "-dn", "-o", "NAME,SIZE,TYPE,MODEL,TRAN"],
        timeout=10,
    )
    if code == 0 and lsblk:
        for ln in lsblk.splitlines():
            parts = ln.split(None, 4)
            if len(parts) < 3:
                continue
            name, size, typ = parts[0], parts[1], parts[2]
            if typ not in {"disk", "rom"}:
                continue
            model = parts[3] if len(parts) > 3 else ""
            tran = parts[4] if len(parts) > 4 else ""
            extra = " ".join(x for x in (model, tran) if x and x != "-").strip()
            disks.append(f"/dev/{name}  {size}" + (f"  {extra}" if extra else ""))
    if not disks:
        _, df_out, _ = run_cmd(
            ["df", "-h", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs"],
            timeout=8,
        )
        if df_out:
            disks.append(df_out.strip()[:800])

    # --- Root mount free ---
    root_free = ""
    try:
        st = os.statvfs("/")
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        root_free = f"{free / 1e9:.1f} GB free / {total / 1e9:.1f} GB on /"
    except OSError:
        pass

    machine = " ".join(x for x in (vendor, product) if x).strip() or "unknown"
    if board and board not in machine:
        machine = f"{machine}  (board: {board})" if machine != "unknown" else f"board: {board}"

    lines = [
        "System Information",
        f"  OS:          {pretty or 'Linux'}  ({uname or '?'})",
        f"  Computer:    {machine}",
        f"  Hostname:    {host or '?'}",
        f"  BIOS:        {bios or 'n/a'}",
        f"  Uptime:      {uptime or 'n/a'}",
        f"  CPU:         {cpu_model or 'unknown'}  ({cpu_cores_logical or '?'} logical cores)",
        f"  Load:        {load or 'n/a'}",
        f"  Memory:      {ram_line}",
        f"  GPU:         {gpu_line}",
        f"  Disks:       {disks[0] if disks else 'n/a'}",
    ]
    for d in disks[1:]:
        lines.append(f"               {d}")
    if root_free:
        lines.append(f"  Storage:     {root_free}")

    msg = "\n".join(lines)
    return ToolResult(
        ok=True,
        message=msg,
        data={
            "os": pretty,
            "hostname": host,
            "machine": {"vendor": vendor, "product": product, "board": board, "bios": bios},
            "cpu": {"model": cpu_model, "logical_cores": cpu_cores_logical, "loadavg": load},
            "memory": {
                "total_kb": mem_total,
                "available_kb": mem_avail,
                "swap_total_kb": swap_total,
                "swap_free_kb": swap_free,
            },
            "gpu": gpus,
            "disks": disks,
            "root": root_free,
            "uptime": uptime,
        },
    )


def _home_folder(_args: dict) -> ToolResult:
    linux_home = Path.home()
    data: dict = {"linux_home": str(linux_home), "cwd": os.getcwd()}
    lines = [f"Linux home: {linux_home}"]
    try:
        from osagent.tools.recent_open import _wsl_windows_home

        win = _wsl_windows_home()
        if win is not None:
            data["windows_home"] = str(win)
            data["windows_home_win"] = "C:\\Users\\" + win.name
            lines.append(f"Windows home (WSL): {win}")
            lines.append(f"Windows home (Win): C:\\Users\\{win.name}")
    except Exception:
        pass
    lines.append(f"cwd: {os.getcwd()}")
    return ToolResult(ok=True, message="\n".join(lines), data=data)


def _uptime(_args: dict) -> ToolResult:
    code, out, err = run_cmd(["uptime"], timeout=5)
    return result_from_cmd(code, out, err)


def _disk_free(_args: dict) -> ToolResult:
    code, out, err = run_cmd(["df", "-h", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs"], timeout=15)
    return result_from_cmd(code, out, err)


def _memory(_args: dict) -> ToolResult:
    code, out, err = run_cmd(["free", "-h"], timeout=5)
    return result_from_cmd(code, out, err)


def _cpu_info(_args: dict) -> ToolResult:
    model = ""
    cores = ""
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("model name") and not model:
                model = line.split(":", 1)[1].strip()
    code, nproc, _ = run_cmd(["nproc"], timeout=5)
    if code == 0:
        cores = nproc
    return ToolResult(
        ok=True,
        message=f"CPU: {model or 'unknown'} | cores: {cores or '?'}",
        data={"model": model, "cores": cores},
    )


def _pkg_search(args: dict) -> ToolResult:
    if package_manager() != "apt":
        return ToolResult(ok=False, message="Only apt is supported in this build")
    q = str(args.get("query") or "").strip()
    if not q:
        return ToolResult(ok=False, message="query required")
    limit = max(1, min(100, int(args.get("limit") or 30)))
    code, out, err = run_cmd(["apt-cache", "search", "--", q], timeout=60)
    if code != 0:
        return result_from_cmd(code, out, err)
    lines = [ln for ln in out.splitlines() if ln.strip()][:limit]
    return ToolResult(
        ok=True,
        message="\n".join(lines) if lines else "No matches",
        data={"matches": lines, "count": len(lines)},
    )


def _pkg_list(args: dict) -> ToolResult:
    if package_manager() != "apt":
        return ToolResult(ok=False, message="Only apt is supported in this build")
    q = str(args.get("query") or "").strip().lower()
    limit = max(1, min(200, int(args.get("limit") or 40)))
    code, out, err = run_cmd(["dpkg-query", "-W", "-f=${Package}\t${Version}\n"], timeout=60)
    if code != 0:
        return result_from_cmd(code, out, err)
    lines = []
    for ln in out.splitlines():
        if q and q not in ln.lower():
            continue
        lines.append(ln)
        if len(lines) >= limit:
            break
    return ToolResult(
        ok=True,
        message="\n".join(lines) if lines else "No packages matched",
        data={"packages": lines, "count": len(lines)},
    )


def _pkg_show(args: dict) -> ToolResult:
    name = str(args.get("name") or "").strip()
    if not _SAFE_PKG.match(name):
        return ToolResult(ok=False, message="Invalid package name")
    code, out, err = run_cmd(["dpkg", "-s", name], timeout=30)
    if code != 0:
        code, out, err = run_cmd(["apt-cache", "show", name], timeout=30)
    return result_from_cmd(code, out[:4000], err)


def _pkg_install(args: dict) -> ToolResult:
    pkgs = _split_packages(str(args.get("packages") or ""))
    if isinstance(pkgs, ToolResult):
        return pkgs
    if package_manager() != "apt":
        return ToolResult(ok=False, message="Only apt is supported in this build")
    from osagent.agent.app_installer import install_app

    try:
        max_tries = int(args.get("max_tries") or 10)
    except (TypeError, ValueError):
        max_tries = 10
    max_tries = max(1, min(10, max_tries))
    update_first = args.get("update_first")
    if update_first is None:
        update_first = True
    # First apt_retry burst, then debug_loop owns remaining repair budget
    first = max(1, min(3, max_tries))
    debug_steps = max(3, min(10, max_tries))

    special, rest = _partition_special_apps(pkgs)
    parts: list[ToolResult] = []
    force = bool(args.get("force") or args.get("reinstall"))
    if "picosurf" in special:
        # GitHub .deb path — not in Debian apt indexes; OK with Brave already installed
        from osagent.first_run import install_picosurf_app

        parts.append(install_picosurf_app(interactive=False, force=force))
    if "goose" in special:
        from osagent.deep_agent import install_goose_cli

        parts.append(install_goose_cli(force=force))
    if "brave" in special:
        from osagent.first_run import install_brave_app

        parts.append(install_brave_app(interactive=False))
    # firefox + remaining plain apt packages
    apt_pkgs = list(rest)
    if "firefox" in special:
        apt_pkgs.append("firefox-esr")
    if apt_pkgs:
        parts.append(
            install_app(
                apt_pkgs,
                max_tries=first,
                max_debug_steps=debug_steps,
                update_first=bool(update_first),
                on_progress=lambda m: print(f"  {m}", flush=True),
            )
        )
    if not parts:
        return ToolResult(ok=False, message="No packages specified")
    if len(parts) == 1:
        return parts[0]
    ok = all(p.ok for p in parts)
    msg = " | ".join(p.message for p in parts)
    data: dict = {"results": [p.data for p in parts]}
    return ToolResult(ok=ok, message=msg, data=data)


def _pkg_remove(args: dict) -> ToolResult:
    pkgs = _split_packages(str(args.get("packages") or ""))
    if isinstance(pkgs, ToolResult):
        return pkgs
    from osagent.agent.app_installer import uninstall_app
    from osagent.first_run import (
        uninstall_brave_app,
        uninstall_firefox_app,
        uninstall_picosurf_app,
        _cleanup_bundle_residuals,
    )

    purge = bool(args.get("purge"))
    special, rest = _partition_special_apps(pkgs)
    parts: list[ToolResult] = []
    if "picosurf" in special:
        parts.append(uninstall_picosurf_app(purge=purge))
    if "goose" in special:
        from osagent.deep_agent import uninstall_goose_cli

        parts.append(uninstall_goose_cli(purge=purge))
    if "brave" in special:
        parts.append(uninstall_brave_app(purge=purge))
    if "firefox" in special:
        parts.append(uninstall_firefox_app(purge=purge))
    if rest:
        parts.append(
            uninstall_app(
                rest,
                max_debug_steps=10,
                purge=purge,
                on_progress=lambda m: print(f"  {m}", flush=True),
            )
        )
        # Desktop/portable cleanup for plain apt apps
        low = {p.lower() for p in rest}
        if any(p.startswith("libreoffice") or p == "office" for p in low):
            _cleanup_bundle_residuals("office")
        if "vlc" in low or "media" in low:
            _cleanup_bundle_residuals("media")
        if "evince" in low or "pdf" in low:
            _cleanup_bundle_residuals("pdf")
        if "eog" in low or "photo" in low or "photos" in low:
            _cleanup_bundle_residuals("photo")
    if not parts:
        return ToolResult(ok=False, message="No packages specified")
    if len(parts) == 1:
        return parts[0]
    ok = all(p.ok for p in parts)
    msg = " | ".join(p.message for p in parts)
    return ToolResult(
        ok=ok,
        message=msg,
        data={"results": [p.data for p in parts]},
    )


def _pkg_update(_args: dict) -> ToolResult:
    cmd = [*_apt_prefix(), "apt-get", "update"]
    code, out, err = run_cmd(cmd, timeout=300, env={"DEBIAN_FRONTEND": "noninteractive"})
    return result_from_cmd(code, out[-2000:], err[-2000:], ok_message="apt-get update done")


def _svc_name(raw: str) -> str | ToolResult:
    name = str(raw or "").strip()
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.@-]*$", name):
        return ToolResult(ok=False, message=f"Invalid service name: {name}")
    return name


def _svc_status(args: dict) -> ToolResult:
    name = _svc_name(args.get("name") or "")
    if isinstance(name, ToolResult):
        return name
    if has_systemd():
        code, out, err = run_cmd(
            ["systemctl", "status", name, "--no-pager", "-l"],
            timeout=20,
        )
        # status returns non-zero when inactive — still useful
        text = out or err
        return ToolResult(
            ok=True,
            message=text[:4000] if text else f"No status for {name}",
            data={"exit_code": code, "name": name},
        )
    if which("service"):
        code, out, err = run_cmd(["service", name, "status"], timeout=20)
        return ToolResult(ok=code == 0, message=(out or err)[:4000], data={"name": name})
    return ToolResult(ok=False, message="No systemctl/service available")


def _svc_list(args: dict) -> ToolResult:
    limit = max(1, min(200, int(args.get("limit") or 50)))
    running_only = bool(args.get("running_only"))
    if has_systemd():
        cmd = ["systemctl", "list-units", "--type=service", "--no-pager", "--plain"]
        if running_only:
            cmd.append("--state=running")
        else:
            cmd.append("--all")
        code, out, err = run_cmd(cmd, timeout=30)
        lines = [ln for ln in out.splitlines() if ln.strip()][: limit + 1]
        return result_from_cmd(code, "\n".join(lines), err)
    init_d = Path("/etc/init.d")
    if init_d.is_dir():
        names = sorted(p.name for p in init_d.iterdir() if p.is_file())[:limit]
        return ToolResult(ok=True, message="\n".join(names), data={"services": names})
    return ToolResult(ok=False, message="Cannot list services on this host")


def _svc_action(args: dict, action: str) -> ToolResult:
    name = _svc_name(args.get("name") or "")
    if isinstance(name, ToolResult):
        return name
    if has_systemd():
        cmd = [*_apt_prefix(), "systemctl", action, name]
        code, out, err = run_cmd(cmd, timeout=60)
        return result_from_cmd(code, out, err, ok_message=f"{action} {name}")
    if which("service"):
        code, out, err = run_cmd([*_apt_prefix(), "service", name, action], timeout=60)
        return result_from_cmd(code, out, err, ok_message=f"{action} {name}")
    return ToolResult(ok=False, message="No systemctl/service available")


def _proc_list(args: dict) -> ToolResult:
    q = str(args.get("query") or "").strip().lower()
    limit = max(1, min(200, int(args.get("limit") or 40)))
    code, out, err = run_cmd(["ps", "aux", "--sort=-%cpu"], timeout=15)
    if code != 0:
        return result_from_cmd(code, out, err)
    lines = out.splitlines()
    header = lines[:1]
    body = []
    for ln in lines[1:]:
        if q and q not in ln.lower():
            continue
        body.append(ln)
        if len(body) >= limit:
            break
    text = "\n".join(header + body)
    return ToolResult(ok=True, message=text[:4000], data={"count": len(body)})


def _proc_kill(args: dict) -> ToolResult:
    pid = int(args["pid"])
    if pid <= 1:
        return ToolResult(ok=False, message="Refusing to signal PID <= 1")
    sig = str(args.get("signal") or "TERM").upper().lstrip("SIG")
    if not re.match(r"^[A-Z0-9]+$", sig):
        return ToolResult(ok=False, message="Invalid signal")
    code, out, err = run_cmd(["kill", f"-{sig}", str(pid)], timeout=10)
    return result_from_cmd(code, out, err, ok_message=f"Sent SIG{sig} to {pid}")


def _net_ifaces(_args: dict) -> ToolResult:
    if which("ip"):
        code, out, err = run_cmd(["ip", "-br", "a"], timeout=10)
        return result_from_cmd(code, out, err)
    code, out, err = run_cmd(["ifconfig", "-a"], timeout=10)
    return result_from_cmd(code, out, err)


def _net_routes(_args: dict) -> ToolResult:
    code, out, err = run_cmd(["ip", "route"], timeout=10)
    return result_from_cmd(code, out, err)


def _net_listening(_args: dict) -> ToolResult:
    if which("ss"):
        code, out, err = run_cmd(["ss", "-tulpn"], timeout=15)
        return result_from_cmd(code, out, err)
    code, out, err = run_cmd(["netstat", "-tulpn"], timeout=15)
    return result_from_cmd(code, out, err)


def _net_ping(args: dict) -> ToolResult:
    host = str(args.get("host") or "").strip()
    if not host or not re.match(r"^[a-zA-Z0-9._:-]+$", host):
        return ToolResult(ok=False, message="Invalid host")
    count = max(1, min(10, int(args.get("count") or 3)))
    code, out, err = run_cmd(["ping", "-c", str(count), "--", host], timeout=30)
    return result_from_cmd(code, out, err)


def _wifi_unblock_sysfs() -> None:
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
                    run_cmd(
                        ["sudo", "-n", "tee", str(soft)],
                        timeout=5,
                        input_text="0\n",
                    )
    except OSError:
        pass


def _wifi_prepare() -> None:
    """Unblock radios and nudge NM wifi ifaces out of unavailable."""
    if which("rfkill"):
        run_cmd(["rfkill", "unblock", "all"], timeout=10)
    else:
        _wifi_unblock_sysfs()
    if not which("nmcli"):
        return
    run_cmd(["nmcli", "networking", "on"], timeout=10)
    run_cmd(["nmcli", "radio", "wifi", "on"], timeout=10)
    code, out, _ = run_cmd(
        ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
        timeout=15,
    )
    for ln in (out or "").splitlines():
        parts = ln.split(":")
        if len(parts) < 3 or parts[1] != "wifi":
            continue
        dev = parts[0]
        run_cmd(["nmcli", "device", "set", dev, "managed", "yes"], timeout=10)
        run_cmd(["ip", "link", "set", dev, "up"], timeout=10)


def _net_wifi_list(_args: dict) -> ToolResult:
    if not which("nmcli"):
        return ToolResult(
            ok=False,
            message="nmcli not found. Install NetworkManager (nmcli).",
        )
    _wifi_prepare()
    run_cmd(["nmcli", "device", "wifi", "rescan"], timeout=20)
    code, out, err = run_cmd(
        ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"],
        timeout=30,
    )
    if code != 0:
        return result_from_cmd(code, out, err)
    lines = [ln for ln in (out or "").splitlines() if ln.strip()][:40]
    if not lines:
        # Help diagnose unavailable radios on older ISOs without rfkill
        _, devs, _ = run_cmd(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"],
            timeout=10,
        )
        tip = (
            "No networks found. If devices say unavailable, soft-unblock then rescan:\n"
            "  for f in /sys/class/rfkill/*/soft; do echo 0 | sudo tee $f; done\n"
            "  nmcli radio wifi on; nmcli device wifi rescan\n"
            f"Devices:\n{devs or '(none)'}"
        )
        return ToolResult(ok=False, message=tip, data={"networks": [], "devices": devs})
    return ToolResult(
        ok=True,
        message="\n".join(lines),
        data={"networks": lines},
    )


def _net_wifi_connect(args: dict) -> ToolResult:
    if not which("nmcli"):
        return ToolResult(ok=False, message="nmcli not found")
    ssid = str(args.get("ssid") or "").strip()
    password = str(args.get("password") or "")
    if not ssid:
        return ToolResult(ok=False, message="ssid is required")
    _wifi_prepare()
    argv = ["nmcli", "device", "wifi", "connect", ssid]
    if password:
        argv.extend(["password", password])
    code, out, err = run_cmd(argv, timeout=60)
    if code != 0 and which("sudo"):
        code, out, err = run_cmd(["sudo", "-n", *argv], timeout=60)
    return result_from_cmd(
        code,
        out,
        err,
        ok_message=f"Connected to Wi‑Fi “{ssid}”",
        data={"ssid": ssid},
    )


def _net_dns(args: dict) -> ToolResult:
    host = str(args.get("host") or "").strip()
    if not host:
        return ToolResult(ok=False, message="host required")
    if which("getent"):
        code, out, err = run_cmd(["getent", "hosts", host], timeout=15)
        if code == 0 and out:
            return result_from_cmd(code, out, err)
    if which("dig"):
        code, out, err = run_cmd(["dig", "+short", host], timeout=15)
        return result_from_cmd(code, out, err)
    code, out, err = run_cmd(["getent", "hosts", host], timeout=15)
    return result_from_cmd(code, out, err)


def _bluetooth_list(_args: dict) -> ToolResult:
    """List adapters + paired/connected devices via bluetoothctl."""
    bt = which("bluetoothctl")
    if not bt:
        return ToolResult(
            ok=False,
            message=(
                "bluetoothctl not found. Install bluez (e.g. sudo apt install bluez). "
                "Bluetooth may be unavailable on this session — "
                "use Windows: ./scripts/run.ps1 --once \"list bluetooth devices\"."
            ),
            data={"supported": False},
        )

    code_show, show_out, show_err = run_cmd([bt, "show"], timeout=10)
    adapters: list[dict] = []
    controller_ok = False
    if code_show == 0 and show_out:
        controller_ok = True
        name = ""
        powered = ""
        discoverable = ""
        address = ""
        for ln in show_out.splitlines():
            s = ln.strip()
            if s.startswith("Controller "):
                parts = s.split(None, 2)
                address = parts[1] if len(parts) > 1 else ""
            elif s.startswith("Name:"):
                name = s.split(":", 1)[1].strip()
            elif s.startswith("Powered:"):
                powered = s.split(":", 1)[1].strip()
            elif s.startswith("Discoverable:"):
                discoverable = s.split(":", 1)[1].strip()
        adapters.append(
            {
                "name": name or "adapter",
                "address": address,
                "powered": powered.lower() == "yes",
                "discoverable": discoverable.lower() == "yes",
            }
        )
    else:
        err = (show_err or show_out or "").strip()
        # Common on WSL / VMs with no BT radio
        if "No default controller" in err or "No such device" in err or code_show != 0:
            from osagent.tools.linux_exec import is_wsl

            if is_wsl():
                hint = (
                    "No Bluetooth controller visible. WSL usually cannot access "
                    "the Windows BT radio — use Windows osagent for host Bluetooth."
                )
            else:
                hint = (
                    "No Bluetooth controller visible. Check rfkill / firmware "
                    "(sudo rfkill unblock bluetooth) or that bluez is running."
                )
            return ToolResult(
                ok=False,
                message=hint if not err else f"{hint}\n({err[:200]})",
                data={"supported": False, "adapters": [], "devices": []},
            )

    def _devices_for(kind: str) -> list[dict]:
        # bluetoothctl devices [Paired|Connected|…] — older builds may ignore filter
        argv = [bt, "devices", kind] if kind else [bt, "devices"]
        code, out, _err = run_cmd(argv, timeout=15)
        rows: list[dict] = []
        if code != 0 or not out:
            return rows
        for ln in out.splitlines():
            s = ln.strip()
            if not s.startswith("Device "):
                continue
            parts = s.split(None, 2)
            if len(parts) < 2:
                continue
            addr = parts[1]
            name = parts[2] if len(parts) > 2 else addr
            rows.append({"address": addr, "name": name, "kind": kind or "known"})
        return rows

    paired = _devices_for("Paired")
    connected = _devices_for("Connected")
    known = _devices_for("")
    by_addr: dict[str, dict] = {}
    paired_addrs = {d["address"] for d in paired}
    conn_addrs = {d["address"] for d in connected}
    # Seed from known devices, then overlay paired/connected filters
    for d in known + paired + connected:
        addr = d["address"]
        row = by_addr.get(addr) or {
            "name": d["name"],
            "address": addr,
            "paired": False,
            "connected": False,
        }
        row["name"] = d["name"] or row["name"]
        if addr in paired_addrs:
            row["paired"] = True
        elif not paired and not connected:
            # Old bluetoothctl: plain "devices" — treat listed as known/paired
            row["paired"] = True
        if addr in conn_addrs:
            row["connected"] = True
            row["paired"] = True
        by_addr[addr] = row

    devices = sorted(
        by_addr.values(), key=lambda r: (not r["connected"], r["name"].lower())
    )
    lines: list[str] = []
    if adapters:
        a = adapters[0]
        lines.append(
            f"Adapter: {a.get('name') or 'Bluetooth'} "
            f"({a.get('address') or '?'}) "
            f"powered={'yes' if a.get('powered') else 'no'}"
        )
    if not devices:
        lines.append("No paired/known Bluetooth devices.")
    else:
        lines.append(f"Devices ({len(devices)}):")
        for i, d in enumerate(devices, 1):
            flags = []
            if d.get("connected"):
                flags.append("connected")
            if d.get("paired"):
                flags.append("paired")
            flag_s = f" [{', '.join(flags)}]" if flags else ""
            lines.append(f"  {i}. {d['name']} ({d['address']}){flag_s}")

    return ToolResult(
        ok=True,
        message="\n".join(lines),
        data={
            "supported": controller_ok,
            "adapters": adapters,
            "devices": devices,
            "result": devices,
        },
    )


def _hw_hint(topic: str) -> str:
    """Platform-aware hint — never suggest Windows tools on bare-metal Linux."""
    from osagent.tools.linux_exec import is_wsl

    if is_wsl():
        return (
            f"{topic} is often unavailable inside WSL (no host hardware passthrough). "
            "Use Windows osagent / run.ps1 for the PC's real devices."
        )
    return (
        f"{topic} needs working desktop audio/display stacks on this Linux session "
        "(PipeWire/Pulse for volume; brightnessctl or /sys backlight for brightness)."
    )


# Back-compat alias used in older call sites
def _wsl_hw_hint(topic: str) -> str:
    return _hw_hint(topic)


def _printers_list(_args: dict) -> ToolResult:
    if not which("lpstat"):
        return ToolResult(
            ok=False,
            message=(
                "lpstat not found (install CUPS: sudo apt install cups). "
                + _wsl_hw_hint("Printers")
            ),
            data={"supported": False},
        )
    code, out, err = run_cmd(["lpstat", "-a"], timeout=15)
    if code != 0 and not out:
        code, out, err = run_cmd(["lpstat", "-p"], timeout=15)
    if code != 0 and not out:
        return ToolResult(
            ok=False,
            message=(err or out or "No printers found")[:4000],
            data={"supported": True, "result": []},
        )
    rows: list[dict] = []
    for ln in out.splitlines():
        s = ln.strip()
        if not s:
            continue
        name = s.split()[0]
        rows.append({"name": name, "raw": s})
    default = _printers_default_name()
    lines = [f"Printers ({len(rows)}):"]
    for i, r in enumerate(rows, 1):
        mark = " [default]" if default and r["name"] == default else ""
        lines.append(f"  {i}. {r['name']}{mark}")
        r["default"] = bool(default and r["name"] == default)
    if not rows:
        lines = ["No CUPS printers configured."]
    return ToolResult(
        ok=True,
        message="\n".join(lines),
        data={"supported": True, "result": rows, "default": default},
    )


def _printers_default_name() -> str | None:
    if not which("lpstat"):
        return None
    code, out, _err = run_cmd(["lpstat", "-d"], timeout=10)
    if code != 0 or not out:
        return None
    # "system default destination: Foo" or "no system default destination"
    m = re.search(r"destination:\s*(\S+)", out, re.I)
    if m and "no system default" not in out.lower():
        return m.group(1)
    return None


def _printers_default(_args: dict) -> ToolResult:
    if not which("lpstat"):
        return ToolResult(
            ok=False,
            message=(
                "lpstat not found (install CUPS: sudo apt install cups). "
                + _wsl_hw_hint("Printers")
            ),
            data={"supported": False},
        )
    name = _printers_default_name()
    if not name:
        code, out, err = run_cmd(["lpstat", "-d"], timeout=10)
        msg = (out or err or "No default printer set.").strip()
        return ToolResult(ok=False, message=msg[:4000], data={"default": None})
    return ToolResult(
        ok=True,
        message=f"Default printer: {name}",
        data={"default": name, "result": [{"name": name, "default": True}]},
    )


def _battery_status(_args: dict) -> ToolResult:
    root = Path("/sys/class/power_supply")
    if not root.is_dir():
        return ToolResult(
            ok=False,
            message="No power_supply sysfs (desktop / VM). " + _wsl_hw_hint("Battery"),
            data={"supported": False},
        )
    bats: list[dict] = []
    for p in sorted(root.iterdir()):
        typ = (p / "type").read_text(encoding="utf-8").strip() if (p / "type").is_file() else ""
        if typ and typ.lower() != "battery":
            continue
        if not (p / "capacity").is_file() and not (p / "energy_now").is_file():
            continue
        cap = None
        if (p / "capacity").is_file():
            try:
                cap = int((p / "capacity").read_text(encoding="utf-8").strip())
            except ValueError:
                cap = None
        status = (
            (p / "status").read_text(encoding="utf-8").strip()
            if (p / "status").is_file()
            else "Unknown"
        )
        bats.append({"name": p.name, "percent": cap, "status": status})
    if not bats:
        return ToolResult(
            ok=False,
            message="No battery present. " + _wsl_hw_hint("Battery"),
            data={"supported": False, "result": []},
        )
    lines = []
    for b in bats:
        pct = f"{b['percent']}%" if b["percent"] is not None else "?"
        lines.append(f"{b['name']}: {pct} ({b['status']})")
    return ToolResult(
        ok=True,
        message="\n".join(lines),
        data={"supported": True, "result": bats},
    )


def _display_info(_args: dict) -> ToolResult:
    if not which("xrandr"):
        return ToolResult(
            ok=False,
            message="xrandr not found (need X11). " + _wsl_hw_hint("Display"),
            data={"supported": False},
        )
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return ToolResult(
            ok=False,
            message="No DISPLAY/WAYLAND_DISPLAY set. " + _wsl_hw_hint("Display"),
            data={"supported": False},
        )
    code, out, err = run_cmd(["xrandr", "--current"], timeout=10)
    if code != 0 and not out:
        return result_from_cmd(code, out, err)
    rows: list[dict] = []
    lines_out: list[str] = []
    for ln in out.splitlines():
        if " connected" in ln:
            parts = ln.split()
            name = parts[0]
            # e.g. eDP-1 connected primary 1920x1080+0+0
            res = ""
            for tok in parts:
                if re.match(r"^\d+x\d+\+\d+\+\d+$", tok) or re.match(r"^\d+x\d+$", tok):
                    res = tok.split("+", 1)[0]
                    break
            rows.append({"output": name, "resolution": res, "raw": ln.strip()})
            lines_out.append(f"{name}: {res or ln.strip()}")
    if not rows:
        return ToolResult(
            ok=True,
            message=out[:4000] or "No connected displays reported.",
            data={"supported": True, "result": []},
        )
    return ToolResult(
        ok=True,
        message="\n".join(lines_out),
        data={"supported": True, "result": rows},
    )


def _backlight_dirs() -> list[Path]:
    root = Path("/sys/class/backlight")
    if not root.is_dir():
        return []
    return [p for p in sorted(root.iterdir()) if (p / "brightness").is_file()]


def _brightnessctl_get() -> ToolResult | None:
    if not which("brightnessctl"):
        return None
    for argv in (
        ["brightnessctl", "-m"],
        ["sudo", "-n", "brightnessctl", "-m"],
    ):
        code, out, err = run_cmd(argv, timeout=10)
        if code != 0 or not out:
            continue
        parts = out.strip().split(",")
        if len(parts) < 4:
            continue
        try:
            pct = int(parts[3].rstrip("%"))
        except ValueError:
            continue
        return ToolResult(
            ok=True,
            message=f"Brightness: {pct}%",
            data={"percent": pct, "device": parts[0], "supported": True},
        )
    return None


def _write_sysfs_brightness(path: Path, value: int) -> tuple[bool, str]:
    """Write backlight brightness; escalate with sudo -n tee when needed."""
    try:
        path.write_text(str(value), encoding="utf-8")
        return True, ""
    except OSError as exc:
        code, _, err = run_cmd(
            ["sudo", "-n", "tee", str(path)],
            timeout=10,
            input_text=str(value),
        )
        if code == 0:
            return True, ""
        return False, err or str(exc)


def _get_brightness(_args: dict) -> ToolResult:
    hit = _brightnessctl_get()
    if hit is not None:
        return hit
    dirs = _backlight_dirs()
    if not dirs:
        return ToolResult(
            ok=False,
            message=(
                "No backlight device (brightnessctl/sysfs). "
                + _hw_hint("Brightness")
            ),
            data={"supported": False},
        )
    d = dirs[0]
    try:
        cur = int((d / "brightness").read_text(encoding="utf-8").strip())
        mx = int((d / "max_brightness").read_text(encoding="utf-8").strip())
    except (OSError, ValueError) as exc:
        return ToolResult(ok=False, message=f"Could not read backlight: {exc}")
    pct = int(round(100.0 * cur / mx)) if mx else 0
    return ToolResult(
        ok=True,
        message=f"Brightness: {pct}%",
        data={"percent": pct, "device": d.name, "supported": True},
    )


def _set_brightness(args: dict) -> ToolResult:
    pct = max(0, min(100, int(args["percent"])))
    last_err = ""
    if which("brightnessctl"):
        for argv in (
            ["brightnessctl", "set", f"{pct}%"],
            ["sudo", "-n", "brightnessctl", "set", f"{pct}%"],
        ):
            code, out, err = run_cmd(argv, timeout=10)
            if code == 0:
                return ToolResult(
                    ok=True,
                    message=f"Brightness set to {pct}%",
                    data={"percent": pct, "supported": True},
                )
            last_err = (err or out or f"exit {code}")[:4000]
        # fall through to sysfs if brightnessctl failed
    dirs = _backlight_dirs()
    if not dirs:
        return ToolResult(
            ok=False,
            message=(
                "No backlight device to set. "
                + _hw_hint("Brightness")
            ),
            data={"supported": False},
        )
    d = dirs[0]
    try:
        mx = int((d / "max_brightness").read_text(encoding="utf-8").strip())
        val = max(0, min(mx, int(round(mx * pct / 100.0))))
    except (OSError, ValueError) as exc:
        return ToolResult(ok=False, message=f"Could not read backlight: {exc}")
    ok, err = _write_sysfs_brightness(d / "brightness", val)
    if not ok:
        tip = (
            " Install brightnessctl (sudo apt install brightnessctl) "
            "or allow passwordless tee to /sys/class/backlight/*/brightness."
        )
        return ToolResult(
            ok=False,
            message=f"Could not set backlight: {err or last_err}.{tip}",
        )
    return ToolResult(
        ok=True,
        message=f"Brightness set to {pct}%",
        data={"percent": pct, "device": d.name, "supported": True},
    )


def _get_contrast(_args: dict) -> ToolResult:
    if which("gsettings"):
        code, out, err = run_cmd(
            [
                "gsettings",
                "get",
                "org.gnome.desktop.a11y.interface",
                "high-contrast",
            ],
            timeout=10,
        )
        if code == 0 and out:
            on = "true" in out.lower()
            return ToolResult(
                ok=True,
                message=f"GNOME high-contrast: {'on' if on else 'off'}",
                data={"high_contrast_on": on, "supported": True},
            )
    return ToolResult(
        ok=False,
        message=(
            "Contrast isn't readable on this Linux session "
            "(no GNOME high-contrast setting). Physical monitor contrast "
            "is usually OSD-only. " + _wsl_hw_hint("Display contrast")
        ),
        data={"supported": False},
    )


def _parse_pactl_volume(out: str) -> int | None:
    # Volume: front-left: 32768 / 50% / -18.06 dB, ...
    m = re.search(r"(\d+)%", out)
    if not m:
        return None
    return max(0, min(100, int(m.group(1))))


def _parse_wpctl_volume(out: str) -> tuple[int | None, bool]:
    # Volume: 0.60 [MUTED]
    muted = "[muted]" in out.lower()
    m = re.search(r"volume:\s*([0-9.]+)", out, re.I)
    if not m:
        return None, muted
    try:
        frac = float(m.group(1))
    except ValueError:
        return None, muted
    return max(0, min(100, int(round(frac * 100)))), muted


def _volume_backend() -> str | None:
    """Prefer PipeWire wpctl (PicoSoul), then pactl, then amixer."""
    if which("wpctl"):
        return "wpctl"
    if which("pactl"):
        return "pactl"
    if which("amixer"):
        return "amixer"
    return None


def _volume_missing_msg() -> str:
    return (
        "No volume tool found (need wpctl, pactl, or amixer). "
        "On PicoSoul: ensure PipeWire is running, or "
        "sudo apt install wireplumber pulseaudio-utils. "
        + _hw_hint("Volume")
    )


def _volume_get(_args: dict) -> ToolResult:
    backend = _volume_backend()
    if backend is None:
        return ToolResult(
            ok=False,
            message=_volume_missing_msg(),
            data={"supported": False},
        )
    if backend == "wpctl":
        code, out, err = run_cmd(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=10
        )
        if code != 0:
            return ToolResult(
                ok=False,
                message=(err or out or "wpctl get-volume failed")[:4000],
                data={"supported": False},
            )
        pct, muted = _parse_wpctl_volume(out)
        if pct is None:
            return ToolResult(ok=False, message=out[:4000] or "Could not parse volume")
        msg = f"Volume: {pct}%" + (" (muted)" if muted else "")
        return ToolResult(
            ok=True,
            message=msg,
            data={"percent": pct, "muted": muted, "supported": True, "backend": "wpctl"},
        )
    if backend == "pactl":
        p = which("pactl")
        assert p
        code, out, err = run_cmd([p, "get-sink-volume", "@DEFAULT_SINK@"], timeout=10)
        if code != 0:
            return ToolResult(
                ok=False,
                message=(err or out or "Could not read volume")[:4000],
                data={"supported": False},
            )
        pct = _parse_pactl_volume(out)
        if pct is None:
            return ToolResult(ok=False, message=out[:4000] or "Could not parse volume")
        mute_code, mute_out, _ = run_cmd(
            [p, "get-sink-mute", "@DEFAULT_SINK@"], timeout=10
        )
        muted = mute_code == 0 and "yes" in (mute_out or "").lower()
        msg = f"Volume: {pct}%" + (" (muted)" if muted else "")
        return ToolResult(
            ok=True,
            message=msg,
            data={"percent": pct, "muted": muted, "supported": True, "backend": "pactl"},
        )
    # amixer
    code, out, err = run_cmd(
        ["amixer", "get", "Master"], timeout=10
    )
    if code != 0:
        return ToolResult(ok=False, message=(err or out or "amixer failed")[:4000])
    pct = _parse_pactl_volume(out)  # also matches NN%
    muted = "[off]" in out.lower()
    if pct is None:
        return ToolResult(ok=False, message=out[:4000] or "Could not parse amixer")
    msg = f"Volume: {pct}%" + (" (muted)" if muted else "")
    return ToolResult(
        ok=True,
        message=msg,
        data={"percent": pct, "muted": muted, "supported": True, "backend": "amixer"},
    )


def _volume_set(args: dict) -> ToolResult:
    backend = _volume_backend()
    if backend is None:
        return ToolResult(
            ok=False, message=_volume_missing_msg(), data={"supported": False}
        )
    pct = max(0, min(100, int(args["percent"])))
    if backend == "wpctl":
        frac = f"{pct / 100.0:.2f}"
        code, out, err = run_cmd(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", frac], timeout=10
        )
    elif backend == "pactl":
        p = which("pactl")
        assert p
        code, out, err = run_cmd(
            [p, "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], timeout=10
        )
    else:
        code, out, err = run_cmd(
            ["amixer", "-q", "set", "Master", f"{pct}%", "unmute"], timeout=10
        )
    if code != 0:
        return ToolResult(ok=False, message=(err or out or f"exit {code}")[:4000])
    return ToolResult(
        ok=True,
        message=f"Volume set to {pct}%",
        data={"percent": pct, "supported": True, "backend": backend},
    )


def _volume_adjust(args: dict) -> ToolResult:
    backend = _volume_backend()
    if backend is None:
        return ToolResult(
            ok=False, message=_volume_missing_msg(), data={"supported": False}
        )
    delta = int(args["delta"])
    if backend == "wpctl":
        # Relative: 5%+ / 5%-
        step = f"{abs(delta)}%" + ("+" if delta >= 0 else "-")
        code, out, err = run_cmd(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", step], timeout=10
        )
    elif backend == "pactl":
        p = which("pactl")
        assert p
        sign = "+" if delta >= 0 else ""
        code, out, err = run_cmd(
            [p, "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{delta}%"], timeout=10
        )
    else:
        got = _volume_get({})
        cur = int((got.data or {}).get("percent") or 50) if got.ok else 50
        return _volume_set({"percent": max(0, min(100, cur + delta))})
    if code != 0:
        return ToolResult(ok=False, message=(err or out or f"exit {code}")[:4000])
    got = _volume_get({})
    after = (got.data or {}).get("percent") if got.ok else None
    msg = f"Volume adjusted by {delta:+d}%"
    if after is not None:
        msg = f"Volume now {after}% ({delta:+d}%)"
    return ToolResult(
        ok=True,
        message=msg,
        data={"delta": delta, "percent": after, "supported": True, "backend": backend},
    )


def _volume_mute(args: dict) -> ToolResult:
    backend = _volume_backend()
    if backend is None:
        return ToolResult(
            ok=False, message=_volume_missing_msg(), data={"supported": False}
        )
    muted = bool(args.get("muted"))
    if backend == "wpctl":
        code, out, err = run_cmd(
            [
                "wpctl",
                "set-mute",
                "@DEFAULT_AUDIO_SINK@",
                "1" if muted else "0",
            ],
            timeout=10,
        )
    elif backend == "pactl":
        p = which("pactl")
        assert p
        code, out, err = run_cmd(
            [p, "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0"], timeout=10
        )
    else:
        code, out, err = run_cmd(
            ["amixer", "-q", "set", "Master", "mute" if muted else "unmute"],
            timeout=10,
        )
    if code != 0:
        return ToolResult(ok=False, message=(err or out or f"exit {code}")[:4000])
    return ToolResult(
        ok=True,
        message="Muted" if muted else "Unmuted",
        data={"muted": muted, "supported": True, "backend": backend},
    )


def _volume_reset(args: dict) -> ToolResult:
    pct = max(0, min(100, int(args.get("percent") or 50)))
    mute_res = _volume_mute({"muted": False})
    set_res = _volume_set({"percent": pct})
    if not set_res.ok:
        return set_res
    extra = "" if mute_res.ok else f" (unmute: {mute_res.message})"
    return ToolResult(
        ok=True,
        message=f"Volume reset to {pct}%{extra}",
        data={"percent": pct, "muted": False, "supported": True},
    )


def _logs_tail(args: dict) -> ToolResult:
    lines = max(1, min(500, int(args.get("lines") or 80)))
    unit = str(args.get("unit") or "").strip()
    path = str(args.get("path") or "").strip()
    if unit:
        if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.@-]*$", unit):
            return ToolResult(ok=False, message="Invalid unit name")
        if not which("journalctl"):
            return ToolResult(ok=False, message="journalctl not available")
        code, out, err = run_cmd(
            ["journalctl", "-u", unit, "-n", str(lines), "--no-pager"],
            timeout=30,
        )
        return result_from_cmd(code, out, err)
    if not path:
        # default syslog
        for candidate in ("/var/log/syslog", "/var/log/messages", "/var/log/kern.log"):
            if Path(candidate).is_file():
                path = candidate
                break
    if not path:
        return ToolResult(ok=False, message="Provide path= or unit=")
    p = Path(path).expanduser()
    if not p.is_file():
        return ToolResult(ok=False, message=f"Not a file: {p}")
    # Prevent reading arbitrary sensitive paths outside /var/log and /tmp without ask —
    # still allow; destructive isn't the issue, privacy is — keep simple for sysadmin agent
    code, out, err = run_cmd(["tail", "-n", str(lines), str(p)], timeout=15)
    return result_from_cmd(code, out, err)


def _users_list(_args: dict) -> ToolResult:
    code, out, err = run_cmd(["getent", "passwd"], timeout=15)
    if code != 0:
        return result_from_cmd(code, out, err)
    rows = []
    for ln in out.splitlines():
        parts = ln.split(":")
        if len(parts) < 7:
            continue
        name, _pw, uid_s, *_rest = parts
        try:
            uid = int(uid_s)
        except ValueError:
            continue
        if uid == 0 or uid >= 1000:
            if name in {"nobody", "nogroup"}:
                continue
            rows.append(f"{name}\tuid={uid}\tshell={parts[6]}\thome={parts[5]}")
    return ToolResult(ok=True, message="\n".join(rows) if rows else "No users", data={"users": rows})


def _users_who(_args: dict) -> ToolResult:
    if which("w"):
        code, out, err = run_cmd(["w"], timeout=10)
        return result_from_cmd(code, out, err)
    code, out, err = run_cmd(["who"], timeout=10)
    return result_from_cmd(code, out, err)


def _open_settings(args: dict) -> ToolResult:
    panel = (args.get("panel") or "").strip().lower()
    if which("picosoul-settings"):
        from osagent.tools.linux_launch import launch_linux_app

        return launch_linux_app("settings")
    candidates: list[list[str]] = []
    if which("gnome-control-center"):
        cmd = ["gnome-control-center"]
        if panel:
            cmd.append(panel)
        candidates.append(cmd)
    if which("systemsettings"):
        candidates.append(["systemsettings"])
    if which("systemsettings5"):
        candidates.append(["systemsettings5"])
    if which("xfce4-settings-manager"):
        candidates.append(["xfce4-settings-manager"])
    if not candidates:
        return ToolResult(
            ok=False,
            message="No desktop settings app found (normal on headless WSL).",
        )
    import subprocess

    from osagent.gui_spawn import popen_gui

    popen_gui(candidates[0])
    return ToolResult(ok=True, message=f"Launched {' '.join(candidates[0])}")


def _set_resolution(args: dict) -> ToolResult:
    if not which("xrandr"):
        return ToolResult(ok=False, message="xrandr not found (need X11 display).")
    width = int(args["width"])
    height = int(args["height"])
    mode = f"{width}x{height}"
    cmd = ["xrandr"]
    output = args.get("output")
    if output:
        cmd.extend(["--output", str(output), "--mode", mode])
    else:
        cmd.extend(["-s", mode])
    code, out, err = run_cmd(cmd, timeout=15)
    return result_from_cmd(code, out, err, ok_message=f"Resolution set to {mode}")


def _list_desktop_apps(args: dict) -> ToolResult:
    q = str(args.get("query") or "").strip().lower()
    limit = max(1, min(200, int(args.get("limit") or 40)))
    roots = [
        Path("/usr/share/applications"),
        Path("/usr/local/share/applications"),
        Path.home() / ".local/share/applications",
    ]
    hits: list[str] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.desktop")):
            name = path.stem
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            label = name
            for ln in text.splitlines():
                if ln.startswith("Name=") and not ln.startswith("Name["):
                    label = ln.split("=", 1)[1].strip()
                    break
            blob = f"{label} {name}".lower()
            if q and q not in blob:
                continue
            hits.append(f"{label}\t{path}")
            if len(hits) >= limit:
                break
        if len(hits) >= limit:
            break
    return ToolResult(
        ok=True,
        message="\n".join(hits) if hits else "No desktop apps matched",
        data={"apps": hits, "count": len(hits)},
    )
