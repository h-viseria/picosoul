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

# apt/dpkg often fail on live USB when /var/log is read-only (Errno 30).
_APT_LOG_DIR = Path("/tmp/picosoul-apt-logs")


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


def _ensure_apt_log_dir() -> Path:
    """Writable log dir so apt/dpkg never touch a RO /var/log."""
    try:
        _APT_LOG_DIR.mkdir(parents=True, exist_ok=True)
        probe = _APT_LOG_DIR / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError:
        # Last resort under /tmp root
        alt = Path("/tmp")
        try:
            alt.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return alt
    return _APT_LOG_DIR


def _apt_log_opts() -> list[str]:
    log_dir = _ensure_apt_log_dir()
    dpkg_log = str(log_dir / "dpkg.log")
    return [
        "-o",
        f"Dir::Log={log_dir}",
        "-o",
        "Dir::Log::Terminal=term.log",
        "-o",
        "Dir::Log::History=history.log",
        "-o",
        f"DPkg::Log={dpkg_log}",
    ]


def _dpkg_log_args() -> list[str]:
    log_dir = _ensure_apt_log_dir()
    return [f"--log={log_dir / 'dpkg.log'}"]


def _looks_readonly(text: str) -> bool:
    t = (text or "").lower()
    if any(
        s in t
        for s in (
            "read-only file system",
            "readonly file system",
            "errno 30",
            "[errno 30]",
            "erofs",
        )
    ):
        return True
    return "oserror" in t and ("log" in t or "read-only" in t or "readonly" in t)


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
    try:
        code, out, _ = _run(
            ["dpkg-query", "-W", "-f=${Status}", name],
            timeout=20,
        )
        return code == 0 and "install ok installed" in (out or "")
    except OSError as exc:
        return False


def diagnose() -> list[str]:
    """Collect clues for dpkg/apt failures (space, locks, broken pkgs, RO logs)."""
    notes: list[str] = []
    for mount in ("/", "/var", "/var/cache/apt", "/var/log", "/tmp"):
        try:
            st = os.statvfs(mount)
            free_mb = (st.f_bavail * st.f_frsize) // (1024 * 1024)
            ro = False
            flags = getattr(st, "f_flag", None)
            if flags is not None and hasattr(os, "ST_RDONLY"):
                ro = bool(flags & os.ST_RDONLY)
            notes.append(f"free_space {mount}={free_mb}MiB{' RO' if ro else ''}")
            if free_mb < 400 and mount in {"/", "/var", "/var/cache/apt"}:
                notes.append(
                    f"LOW_SPACE on {mount} ({free_mb}MiB) — LibreOffice needs "
                    "~500MB+ free; enable persistence or free space"
                )
        except OSError as exc:
            notes.append(f"statvfs {mount}: {exc}")

    # Detect RO /var/log by probing a write
    for log_root in (Path("/var/log"), Path("/var/log/apt")):
        try:
            if not log_root.exists():
                notes.append(f"missing {log_root}")
                continue
            probe = log_root / ".picosoul_write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except OSError as exc:
            notes.append(f"READ_ONLY_LOG {log_root}: {exc}")

    for lock in (
        "/var/lib/dpkg/lock-frontend",
        "/var/lib/dpkg/lock",
        "/var/cache/apt/archives/lock",
        "/var/lib/apt/lists/lock",
    ):
        if Path(lock).exists():
            notes.append(f"lock_present {lock}")

    try:
        code, out, err = _run([*_apt_prefix(), "dpkg", *_dpkg_log_args(), "--audit"], timeout=60)
        blob = ((out or "") + "\n" + (err or "")).strip()
        if blob:
            notes.append("dpkg_audit: " + blob[:400])
    except OSError as exc:
        notes.append(f"dpkg_audit_error: {exc}")

    for log in (
        "/var/log/apt/term.log",
        "/var/log/dpkg.log",
        str(_APT_LOG_DIR / "term.log"),
        str(_APT_LOG_DIR / "dpkg.log"),
    ):
        path = Path(log)
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
            interesting = [
                ln
                for ln in lines
                if re.search(r"error|failed|dpkg returned|not enough|read-only", ln, re.I)
            ]
            if interesting:
                notes.append(f"{log}: " + " | ".join(interesting[-5:])[:500])
        except OSError as exc:
            notes.append(f"log_read {log}: {exc}")

    return notes


def repair_step(step: str) -> InstallAttempt:
    """One repair action. Returns attempt record."""
    prefix = _apt_prefix()
    try:
        if step == "wait_locks":
            time.sleep(2)
            return InstallAttempt(0, step, True, "waited for locks")
        if step == "fix_readonly_logs":
            log_dir = _ensure_apt_log_dir()
            # Best-effort: make classic paths writable via bind or symlink replacement
            detail_bits = [f"apt logs → {log_dir}"]
            for classic in ("/var/log/apt",):
                p = Path(classic)
                try:
                    if p.is_dir():
                        # If RO, leave it; apt uses Dir::Log override
                        probe = p / ".picosoul_write_probe"
                        try:
                            probe.write_text("ok", encoding="utf-8")
                            probe.unlink(missing_ok=True)
                            detail_bits.append(f"{classic} writable")
                        except OSError:
                            detail_bits.append(f"{classic} RO — using {log_dir}")
                    else:
                        # Create under /tmp and symlink if parent writable
                        detail_bits.append(f"{classic} missing")
                except OSError as exc:
                    detail_bits.append(f"{classic}: {exc}")
            # Ensure dpkg can write its log
            try:
                (log_dir / "dpkg.log").touch(exist_ok=True)
            except OSError as exc:
                detail_bits.append(f"touch dpkg.log: {exc}")
            return InstallAttempt(0, step, True, "; ".join(detail_bits))
        if step == "clear_stale_locks":
            running = False
            for pat in ("apt-get", "apt", "dpkg", "unattended-upgr"):
                c, o, _ = _run(["pgrep", "-x", pat], timeout=5)
                if c == 0 and (o or "").strip():
                    running = True
                    break
            if running:
                return InstallAttempt(
                    0, step, False, "apt/dpkg still running — skipped lock clear"
                )
            removed = []
            for lock in (
                "/var/lib/dpkg/lock-frontend",
                "/var/lib/dpkg/lock",
                "/var/cache/apt/archives/lock",
                "/var/lib/apt/lists/lock",
            ):
                p = Path(lock)
                if p.exists():
                    c, _, _ = _run([*prefix, "rm", "-f", lock], timeout=10)
                    if c == 0:
                        removed.append(lock)
            return InstallAttempt(
                0, step, True, "cleared: " + (", ".join(removed) if removed else "none")
            )
        if step == "dpkg_configure":
            c, out, err = _run(
                [*prefix, "dpkg", *_dpkg_log_args(), "--configure", "-a"],
                timeout=600,
            )
            return InstallAttempt(0, step, c == 0, ((err or out) or "")[-500:])
        if step == "apt_fix_broken":
            c, out, err = _run(
                [*prefix, "apt-get", *_apt_log_opts(), "-y", "-f", "install"],
                timeout=600,
            )
            return InstallAttempt(0, step, c == 0, ((err or out) or "")[-500:])
        if step == "apt_clean":
            c, out, err = _run(
                [*prefix, "apt-get", *_apt_log_opts(), "clean"],
                timeout=120,
            )
            _run([*prefix, "apt-get", *_apt_log_opts(), "autoclean"], timeout=120)
            return InstallAttempt(0, step, c == 0, "cleaned apt caches")
        if step == "apt_update":
            c, out, err = _run(
                [*prefix, "apt-get", *_apt_log_opts(), "update"],
                timeout=300,
            )
            return InstallAttempt(0, step, c == 0, ((err or out) or "")[-400:])
        return InstallAttempt(0, step, False, "unknown repair step")
    except OSError as exc:
        return InstallAttempt(0, step, False, f"OSError: {exc}")


def _install_once(packages: list[str], *, no_recommends: bool) -> tuple[bool, str]:
    prefix = _apt_prefix()
    cmd = [*prefix, "apt-get", *_apt_log_opts(), "install", "-y"]
    if no_recommends:
        cmd.append("--no-install-recommends")
    cmd.extend(["--", *packages])
    try:
        code, out, err = _run(cmd, timeout=900)
        blob = ((err or "") + "\n" + (out or "")).strip()
        return code == 0, blob[-1200:]
    except OSError as exc:
        return False, f"OSError: {exc}"


def install_packages(
    packages: list[str] | tuple[str, ...],
    *,
    max_tries: int = 10,
    no_recommends: bool = True,
    update_first: bool = True,
) -> InstallReport:
    """
    Install packages with up to max_tries attempts.
    Each failure: diagnose + repair (RO logs / configure / -f / locks / clean) then retry.
    Never lets a single OSError (e.g. RO /var/log/*.log) abort the whole loop.
    """
    if package_manager() != "apt":
        return InstallReport(ok=False, message="Only apt is supported", packages=list(packages))

    pkgs = expand_packages(list(packages))
    if not pkgs:
        return InstallReport(ok=False, message="No valid package names", packages=[])

    report = InstallReport(ok=False, message="", packages=pkgs)
    attempts: list[InstallAttempt] = []

    repair_cycle = [
        "fix_readonly_logs",
        "dpkg_configure",
        "apt_fix_broken",
        "clear_stale_locks",
        "apt_clean",
        "apt_update",
        "wait_locks",
    ]

    try:
        report.diagnosis = diagnose()
    except OSError as exc:
        report.diagnosis = [f"diagnose_error: {exc}"]

    # Always redirect logs before first apt touch
    attempts.append(repair_step("fix_readonly_logs"))

    if update_first:
        att = repair_step("apt_update")
        att.n = 0
        attempts.append(att)

    try:
        pending = [p for p in pkgs if not _pkg_installed(p)]
    except OSError:
        pending = list(pkgs)

    if not pending:
        report.ok = True
        report.installed = list(pkgs)
        report.message = "Already installed: " + ", ".join(pkgs)
        report.attempts = attempts
        return report

    try_n = 0
    one_by_one = len(pending) > 1 and any(
        p.startswith("libreoffice") for p in pending
    )

    while try_n < max_tries and pending:
        try_n += 1
        batch = pending[:1] if one_by_one else list(pending)
        try:
            ok, detail = _install_once(batch, no_recommends=no_recommends)
        except OSError as exc:
            ok, detail = False, f"OSError: {exc}"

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

        # Failed — diagnose + repair
        try:
            report.diagnosis = diagnose()
        except OSError as exc:
            report.diagnosis.append(f"diagnose_error: {exc}")

        if _looks_readonly(detail) or any("READ_ONLY_LOG" in d for d in report.diagnosis):
            att = repair_step("fix_readonly_logs")
            att.n = try_n
            attempts.append(att)

        low_space = any("LOW_SPACE" in d for d in report.diagnosis)
        if low_space:
            att = repair_step("apt_clean")
            att.n = try_n
            attempts.append(att)

        step = repair_cycle[(try_n - 1) % len(repair_cycle)]
        att = repair_step(step)
        att.n = try_n
        attempts.append(att)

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

        if (
            "dpkg returned an error code (2)" in detail
            or "error code (2)" in detail
            or _looks_readonly(detail)
        ):
            att = repair_step("dpkg_configure")
            att.n = try_n
            attempts.append(att)
            att = repair_step("apt_fix_broken")
            att.n = try_n
            attempts.append(att)

    try:
        installed = [p for p in pkgs if _pkg_installed(p)]
    except OSError:
        installed = []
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

    diag = "; ".join(report.diagnosis[:8]) if report.diagnosis else ""
    last = ""
    for a in reversed(attempts):
        if a.detail and not a.ok:
            last = a.detail
            break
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
