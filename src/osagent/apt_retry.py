"""Hardened apt/dpkg install with diagnose → repair → retry (live USB friendly)."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from osagent.tools.linux_exec import package_manager, run_cmd, which

_SAFE_PKG = re.compile(r"^[a-z0-9][a-z0-9.+_-]*$", re.I)

# LibreOffice metapackage pulls a lot; prefer components (writer first).
_OFFICE_EXPAND: dict[str, tuple[str, ...]] = {
    "libreoffice": (
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "libreoffice-gtk3",
    ),
    "libreoffice-still": (
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "libreoffice-gtk3",
    ),
    "office": (
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "libreoffice-gtk3",
    ),
}


@dataclass
class InstallAttempt:
    n: int
    action: str
    ok: bool
    detail: str = ""


@dataclass
class InstallReport:
    ok: bool
    message: str
    packages: list[str] = field(default_factory=list)
    installed: list[str] = field(default_factory=list)
    attempts: list[InstallAttempt] = field(default_factory=list)
    diagnosis: list[str] = field(default_factory=list)


def _apt_prefix() -> list[str]:
    if hasattr(os, "geteuid") and os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


def _env() -> dict[str, str]:
    return {
        "DEBIAN_FRONTEND": "noninteractive",
        "APT_LISTCHANGES_FRONTEND": "none",
        "NEEDRESTART_MODE": "a",
    }


def _run(argv: list[str], *, timeout: int = 600) -> tuple[int, str, str]:
    return run_cmd(argv, timeout=timeout, env=_env())


def expand_packages(packages: list[str] | tuple[str, ...]) -> list[str]:
    """Expand aliases like libreoffice → writer/calc/impress/gtk3."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in packages:
        name = (raw or "").strip().lower()
        if not name:
            continue
        group = _OFFICE_EXPAND.get(name)
        names = list(group) if group else [name]
        for n in names:
            if not _SAFE_PKG.match(n):
                continue
            if n not in seen:
                seen.add(n)
                out.append(n)
    return out


def _pkg_installed(name: str) -> bool:
    code, out, _ = _run(
        ["dpkg-query", "-W", "-f=${Status}", name],
        timeout=20,
    )
    return code == 0 and "install ok installed" in (out or "")


def diagnose() -> list[str]:
    """Collect clues for dpkg/apt failures (space, locks, broken pkgs)."""
    notes: list[str] = []
    # Free space on / and /var
    for mount in ("/", "/var", "/var/cache/apt"):
        try:
            st = os.statvfs(mount)
            free_mb = (st.f_bavail * st.f_frsize) // (1024 * 1024)
            notes.append(f"free_space {mount}={free_mb}MiB")
            if free_mb < 400:
                notes.append(
                    f"LOW_SPACE on {mount} ({free_mb}MiB) — LibreOffice needs "
                    "~500MB+ free; enable persistence or free space"
                )
        except OSError:
            pass

    for lock in (
        "/var/lib/dpkg/lock-frontend",
        "/var/lib/dpkg/lock",
        "/var/cache/apt/archives/lock",
        "/var/lib/apt/lists/lock",
    ):
        p = Path(lock)
        if p.exists():
            notes.append(f"lock_present {lock}")

    code, out, err = _run([*_apt_prefix(), "dpkg", "--audit"], timeout=60)
    blob = ((out or "") + "\n" + (err or "")).strip()
    if blob:
        notes.append("dpkg_audit: " + blob[:400])

    # Recent apt errors
    for log in ("/var/log/apt/term.log", "/var/log/dpkg.log"):
        path = Path(log)
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
            interesting = [
                ln
                for ln in lines
                if re.search(r"error|failed|dpkg returned|not enough", ln, re.I)
            ]
            if interesting:
                notes.append(f"{log}: " + " | ".join(interesting[-5:])[:500])
        except OSError:
            pass

    return notes


def repair_step(step: str) -> InstallAttempt:
    """One repair action. Returns attempt record."""
    prefix = _apt_prefix()
    if step == "wait_locks":
        time.sleep(2)
        return InstallAttempt(0, step, True, "waited for locks")
    if step == "clear_stale_locks":
        # Only remove locks if no apt/dpkg process is running
        running = False
        for pat in ("apt-get", "apt", "dpkg", "unattended-upgr"):
            c, o, _ = _run(["pgrep", "-x", pat], timeout=5)
            if c == 0 and (o or "").strip():
                running = True
                break
        if running:
            return InstallAttempt(0, step, False, "apt/dpkg still running — skipped lock clear")
        removed = []
        for lock in (
            "/var/lib/dpkg/lock-frontend",
            "/var/lib/dpkg/lock",
            "/var/cache/apt/archives/lock",
            "/var/lib/apt/lists/lock",
        ):
            p = Path(lock)
            if p.exists():
                c, _, e = _run([*prefix, "rm", "-f", lock], timeout=10)
                if c == 0:
                    removed.append(lock)
        return InstallAttempt(
            0, step, True, "cleared: " + (", ".join(removed) if removed else "none")
        )
    if step == "dpkg_configure":
        c, out, err = _run([*prefix, "dpkg", "--configure", "-a"], timeout=600)
        return InstallAttempt(
            0, step, c == 0, ((err or out) or "")[-500:]
        )
    if step == "apt_fix_broken":
        c, out, err = _run(
            [*prefix, "apt-get", "-y", "-f", "install"],
            timeout=600,
        )
        return InstallAttempt(0, step, c == 0, ((err or out) or "")[-500:])
    if step == "apt_clean":
        c, out, err = _run([*prefix, "apt-get", "clean"], timeout=120)
        _run([*prefix, "apt-get", "autoclean"], timeout=120)
        return InstallAttempt(0, step, c == 0, "cleaned apt caches")
    if step == "apt_update":
        c, out, err = _run([*prefix, "apt-get", "update"], timeout=300)
        return InstallAttempt(0, step, c == 0, ((err or out) or "")[-400:])
    return InstallAttempt(0, step, False, "unknown repair step")


def _install_once(packages: list[str], *, no_recommends: bool) -> tuple[bool, str]:
    prefix = _apt_prefix()
    cmd = [*prefix, "apt-get", "install", "-y"]
    if no_recommends:
        cmd.append("--no-install-recommends")
    cmd.extend(["--", *packages])
    code, out, err = _run(cmd, timeout=900)
    blob = ((err or "") + "\n" + (out or "")).strip()
    return code == 0, blob[-1200:]


def install_packages(
    packages: list[str] | tuple[str, ...],
    *,
    max_tries: int = 10,
    no_recommends: bool = True,
    update_first: bool = True,
) -> InstallReport:
    """
    Install packages with up to max_tries attempts.
    Each failure: diagnose + repair (configure / -f install / locks / clean) then retry.
    LibreOffice alias expands to writer/calc/impress installed one-by-one if the batch fails.
    """
    if package_manager() != "apt":
        return InstallReport(ok=False, message="Only apt is supported", packages=list(packages))

    pkgs = expand_packages(list(packages))
    if not pkgs:
        return InstallReport(ok=False, message="No valid package names", packages=[])

    report = InstallReport(ok=False, message="", packages=pkgs)
    report.diagnosis = diagnose()
    attempts: list[InstallAttempt] = []

    repair_cycle = [
        "wait_locks",
        "dpkg_configure",
        "apt_fix_broken",
        "clear_stale_locks",
        "apt_clean",
        "apt_update",
    ]

    if update_first:
        att = repair_step("apt_update")
        att.n = 0
        attempts.append(att)

    # Already installed?
    pending = [p for p in pkgs if not _pkg_installed(p)]
    if not pending:
        report.ok = True
        report.installed = list(pkgs)
        report.message = "Already installed: " + ", ".join(pkgs)
        report.attempts = attempts
        return report

    try_n = 0
    # Strategy A: install all pending together
    # Strategy B (after failures / office): one package at a time
    one_by_one = False

    while try_n < max_tries and pending:
        try_n += 1
        batch = pending[:1] if one_by_one else list(pending)
        ok, detail = _install_once(batch, no_recommends=no_recommends)
        attempts.append(
            InstallAttempt(
                n=try_n,
                action="install " + ",".join(batch),
                ok=ok,
                detail=detail[-600:],
            )
        )
        if ok:
            for p in batch:
                if p in pending:
                    pending.remove(p)
            continue

        # Failed — diagnose + one repair step (rotate)
        report.diagnosis = diagnose()
        low_space = any("LOW_SPACE" in d for d in report.diagnosis)
        if low_space and try_n >= 2:
            # Still try clean once more then give a clear message
            att = repair_step("apt_clean")
            att.n = try_n
            attempts.append(att)

        step = repair_cycle[(try_n - 1) % len(repair_cycle)]
        att = repair_step(step)
        att.n = try_n
        attempts.append(att)

        # Switch to one-by-one after first batch failure (helps LibreOffice / dpkg 2)
        if not one_by_one and len(pending) > 1:
            one_by_one = True
            attempts.append(
                InstallAttempt(
                    try_n,
                    "strategy",
                    True,
                    "switching to one-package-at-a-time after batch failure",
                )
            )

        # dpkg error 2 often needs configure -a immediately
        if "dpkg returned an error code (2)" in detail or "error code (2)" in detail:
            att = repair_step("dpkg_configure")
            att.n = try_n
            attempts.append(att)
            att = repair_step("apt_fix_broken")
            att.n = try_n
            attempts.append(att)

    installed = [p for p in pkgs if _pkg_installed(p)]
    report.installed = installed
    report.attempts = attempts
    still = [p for p in pkgs if p not in installed]

    if not still:
        report.ok = True
        report.message = (
            f"Installed OK ({len(installed)} packages) after {try_n} try(ies): "
            + ", ".join(installed)
        )
        return report

    # Partial success
    diag = "; ".join(report.diagnosis[:6]) if report.diagnosis else ""
    last = attempts[-1].detail if attempts else ""
    report.ok = False
    report.message = (
        f"Install incomplete after {try_n} tries. "
        f"Installed: {', '.join(installed) or '(none)'}. "
        f"Still missing: {', '.join(still)}. "
        f"Diagnosis: {diag}. Last error: {last[:400]}"
    )
    return report


def report_to_dict(report: InstallReport) -> dict[str, Any]:
    return {
        "ok": report.ok,
        "message": report.message,
        "packages": report.packages,
        "installed": report.installed,
        "diagnosis": report.diagnosis,
        "attempts": [
            {"n": a.n, "action": a.action, "ok": a.ok, "detail": a.detail[:400]}
            for a in report.attempts
        ],
    }
