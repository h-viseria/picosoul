"""
Bounded multi-step debug/repair loop for failed OS tasks.

Used by the application installer: try action → on failure classify → repair →
retry, up to max_steps. Successful repair sequences are stored as playbooks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from osagent.tools.linux_exec import run_cmd, which

RetryFn = Callable[[], tuple[bool, str, dict[str, Any]]]
# retry_fn returns (ok, message, data)


@dataclass
class DebugStep:
    n: int
    action: str
    ok: bool
    detail: str = ""
    error_class: str = ""


@dataclass
class DebugReport:
    ok: bool
    message: str
    error_class: str = "unknown"
    steps: list[DebugStep] = field(default_factory=list)
    repairs_applied: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


def classify_error(text: str, *, diagnosis: list[str] | None = None) -> str:
    """Map apt/dpkg/tool failure text → a repair class."""
    blob = ((text or "") + "\n" + "\n".join(diagnosis or [])).lower()

    if any(
        s in blob
        for s in (
            "stale file handle",
            "errno 116",
            "[errno 116]",
            "estale",
        )
    ):
        return "stale_log"
    if any(
        s in blob
        for s in (
            "read-only file system",
            "readonly file system",
            "errno 30",
            "[errno 30]",
            "erofs",
            "stale_or_bad_log",
            "read_only_log",
        )
    ):
        return "readonly_log"
    if any(
        s in blob
        for s in (
            "no space left",
            "low_space",
            "not enough space",
            "insufficient space",
            "enospc",
        )
    ):
        return "low_space"
    # Do NOT match bare "lock_present" — Debian lock *files* always exist;
    # that was misclassifying every failure as apt_lock (webkit never retried).
    if any(
        s in blob
        for s in (
            "unable to open/create triggers lock",
            "triggers lock file",
            "triggers database lock",
            "dpkg_triggers_missing",
            "dpkg_triggers_unwritable",
        )
    ):
        return "dpkg_admin"
    if any(
        s in blob
        for s in (
            "could not get lock",
            "unable to acquire the dpkg frontend lock",
            "is another process using it",
            "lock_held ",
            "dpkg frontend lock",
        )
    ):
        return "apt_lock"
    # Truncated/corrupt apt indexes (common on live USB after partial update)
    if any(
        s in blob
        for s in (
            "mergelist",
            "section with no package: header",
            "no package: header",
            "package lists or status file could not be parsed",
            "corrupt_apt_lists",
        )
    ):
        return "corrupt_lists"
    if any(
        s in blob
        for s in (
            "dpkg returned an error code",
            "error code (2)",
            "dpkg was interrupted",
            "dpkg_audit",
            "broken packages",
            "unmet dependencies",
            "you have held broken packages",
        )
    ):
        return "dpkg_broken"
    # Wrong / unknown package name is NOT a network failure (was causing debug[1..10])
    if any(
        s in blob
        for s in (
            "unable to locate package",
            "has no installation candidate",
            "couldn't find any package",
            "is not installed, so not removed",
            "is not installed, so not purged",
        )
    ):
        return "missing_package"
    if any(
        s in blob
        for s in (
            "temporary failure resolving",
            "could not resolve",
            "network is unreachable",
            "failed to fetch",
            "connection failed",
            "hash sum mismatch",
            "undetermined error",
            "connection timed out",
            "error writing to output file",
            "write error",
            "still missing: libwebkit",
            "still missing: libjavascriptcore",
        )
    ):
        return "network"
    if "term.log" in blob or "/var/log/apt" in blob:
        return "stale_log"
    return "unknown"


def _apt_prefix() -> list[str]:
    import os

    if hasattr(os, "geteuid") and os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


def _run(argv: list[str], *, timeout: int = 300) -> tuple[int, str, str]:
    return run_cmd(
        argv,
        timeout=timeout,
        env={
            "DEBIAN_FRONTEND": "noninteractive",
            "APT_LISTCHANGES_FRONTEND": "none",
            "NEEDRESTART_MODE": "a",
        },
    )


def observe_package_failure() -> list[str]:
    """Quick diagnosis notes for package install/remove failures."""
    notes: list[str] = []
    try:
        from osagent.apt_retry import diagnose

        notes.extend(diagnose())
    except Exception as exc:  # noqa: BLE001
        notes.append(f"diagnose_error: {exc}")
    return notes


def apply_repair(repair_id: str) -> DebugStep:
    """Run one named repair. Prefer apt_retry helpers when available."""
    prefix = _apt_prefix()
    try:
        if repair_id in {"fix_stale_apt_logs", "fix_readonly_logs"}:
            from osagent.apt_retry import repair_var_log_apt

            att = repair_var_log_apt()
            return DebugStep(
                0,
                repair_id,
                att.ok,
                att.detail,
                error_class="stale_log",
            )
        if repair_id == "apt_clean":
            from osagent.apt_retry import repair_step

            att = repair_step("apt_clean")
            return DebugStep(0, repair_id, att.ok, att.detail, "low_space")
        if repair_id == "ensure_dpkg_admin":
            from osagent.apt_retry import repair_step

            att = repair_step("ensure_dpkg_admin")
            return DebugStep(0, repair_id, att.ok, att.detail, "dpkg_admin")
        if repair_id == "dpkg_configure":
            from osagent.apt_retry import repair_step

            att = repair_step("dpkg_configure")
            return DebugStep(0, repair_id, att.ok, att.detail, "dpkg_broken")
        if repair_id == "apt_fix_broken":
            from osagent.apt_retry import repair_step

            att = repair_step("apt_fix_broken")
            return DebugStep(0, repair_id, att.ok, att.detail, "dpkg_broken")
        if repair_id == "clear_stale_locks":
            from osagent.apt_retry import repair_step

            att = repair_step("clear_stale_locks")
            return DebugStep(0, repair_id, att.ok, att.detail, "apt_lock")
        if repair_id == "wait_locks":
            from osagent.apt_retry import repair_step

            att = repair_step("wait_locks")
            return DebugStep(0, repair_id, att.ok, att.detail, "apt_lock")
        if repair_id == "apt_update":
            from osagent.apt_retry import repair_step

            att = repair_step("apt_update")
            return DebugStep(0, repair_id, att.ok, att.detail, "network")
        if repair_id == "ensure_apt_sources":
            from osagent.apt_retry import repair_step

            att = repair_step("ensure_apt_sources")
            return DebugStep(0, repair_id, att.ok, att.detail, "missing_package")
        if repair_id == "fix_corrupt_apt_lists":
            from osagent.apt_retry import repair_step

            att = repair_step("fix_corrupt_apt_lists")
            return DebugStep(0, repair_id, att.ok, att.detail, "corrupt_lists")
        if repair_id == "df_report":
            code, out, err = _run(["df", "-h", "/", "/var", "/tmp"], timeout=20)
            return DebugStep(
                0,
                repair_id,
                code == 0,
                (out or err)[-500:],
                "low_space",
            )
        if repair_id == "network_ping":
            code, out, err = _run(
                ["ping", "-c", "1", "-W", "3", "deb.debian.org"],
                timeout=15,
            )
            return DebugStep(
                0,
                repair_id,
                code == 0,
                (out or err or "ping failed")[-300:],
                "network",
            )
        # Fallback shell repair id
        return DebugStep(0, repair_id, False, f"unknown repair: {repair_id}")
    except Exception as exc:  # noqa: BLE001
        return DebugStep(0, repair_id, False, f"{type(exc).__name__}: {exc}")


# Default repair playbooks per error class (ordered).
_DEFAULT_REPAIRS: dict[str, list[str]] = {
    "stale_log": ["fix_stale_apt_logs", "dpkg_configure", "apt_fix_broken"],
    "readonly_log": ["fix_stale_apt_logs", "dpkg_configure", "apt_fix_broken"],
    "low_space": ["df_report", "apt_clean", "fix_stale_apt_logs"],
    "apt_lock": [
        "wait_locks",
        "clear_stale_locks",
        "dpkg_configure",
        "apt_update",
    ],
    "dpkg_admin": [
        "ensure_dpkg_admin",
        "wait_locks",
        "dpkg_configure",
        "apt_fix_broken",
    ],
    "corrupt_lists": [
        "ensure_apt_sources",  # drop *-updates first
        "fix_corrupt_apt_lists",
        "apt_update",
        "apt_clean",
    ],
    "dpkg_broken": [
        "fix_stale_apt_logs",
        "dpkg_configure",
        "apt_fix_broken",
        "apt_clean",
    ],
    "network": [
        "network_ping",
        "ensure_apt_sources",
        "apt_clean",
        "apt_update",
        "wait_locks",
    ],
    # Real Debian packages "Unable to locate" → fix sources/indexes first
    "missing_package": ["ensure_apt_sources", "apt_update", "fix_stale_apt_logs"],
    "unknown": [
        "ensure_apt_sources",
        "ensure_dpkg_admin",
        "fix_stale_apt_logs",
        "dpkg_configure",
        "apt_fix_broken",
        "clear_stale_locks",
        "apt_clean",
        "apt_update",
    ],
}


def repairs_for(
    error_class: str,
    *,
    domain: str,
    packages: list[str] | None = None,
) -> list[str]:
    """Learned playbook first, then defaults."""
    try:
        from osagent.agent.learned_playbooks import lookup_playbook

        learned = lookup_playbook(
            domain=domain,
            error_class=error_class,
            packages=packages,
        )
        if learned:
            # Merge learned ahead of defaults (dedupe)
            defaults = _DEFAULT_REPAIRS.get(error_class) or _DEFAULT_REPAIRS["unknown"]
            out: list[str] = []
            for r in learned + defaults:
                if r not in out:
                    out.append(r)
            return out
    except Exception:
        pass
    return list(_DEFAULT_REPAIRS.get(error_class) or _DEFAULT_REPAIRS["unknown"])


def run_debug_loop(
    *,
    domain: str,
    retry_fn: RetryFn,
    initial_error: str,
    packages: list[str] | None = None,
    max_steps: int = 10,
    on_step: Callable[[DebugStep], None] | None = None,
) -> DebugReport:
    """
    Multi-step debug: classify → apply next repair → retry_fn, until ok or budget.

    retry_fn should re-attempt the original task (install/uninstall) and return
    (ok, message, data).
    """
    max_steps = max(1, min(10, int(max_steps)))
    diagnosis = observe_package_failure()
    error_class = classify_error(initial_error, diagnosis=diagnosis)
    plan = repairs_for(error_class, domain=domain, packages=packages)
    steps: list[DebugStep] = []
    repairs_applied: list[str] = []
    last_msg = initial_error
    last_data: dict[str, Any] = {"diagnosis": diagnosis}

    # Step 0: record failure observation
    obs = DebugStep(
        0,
        "observe",
        False,
        f"class={error_class}; " + "; ".join(diagnosis[:4])[:400],
        error_class,
    )
    steps.append(obs)
    if on_step:
        on_step(obs)

    # Typos / unknown names — fail fast. Known Debian pkgs still get sources+update.
    if error_class == "missing_package":
        try:
            from osagent.apt_retry import likely_real_debian_packages

            real = likely_real_debian_packages(packages)
        except Exception:
            real = False
        if not real or not plan:
            return DebugReport(
                ok=False,
                message=(
                    "Package not found or not installed — "
                    "check the name (e.g. brave→brave-browser, picosurf→pico-surf)."
                ),
                steps=steps,
                repairs_applied=repairs_applied,
                error_class=error_class,
                data=last_data,
            )
    elif not plan:
        return DebugReport(
            ok=False,
            message=last_msg,
            steps=steps,
            repairs_applied=repairs_applied,
            error_class=error_class,
            data=last_data,
        )

    repair_idx = 0
    for n in range(1, max_steps + 1):
        # Apply next repair (cycle plan if needed)
        if plan:
            repair_id = plan[repair_idx % len(plan)]
            repair_idx += 1
            step = apply_repair(repair_id)
            step.n = n
            step.error_class = error_class
            steps.append(step)
            repairs_applied.append(repair_id)
            if on_step:
                on_step(step)
        else:
            n = n  # no repair available

        # Retry the original task
        try:
            ok, msg, data = retry_fn()
        except Exception as exc:  # noqa: BLE001
            ok, msg, data = False, f"{type(exc).__name__}: {exc}", {}
        last_msg = msg
        last_data = dict(data or {})
        last_data["diagnosis"] = diagnosis
        retry_step = DebugStep(
            n,
            "retry",
            ok,
            (msg or "")[:500],
            error_class,
        )
        steps.append(retry_step)
        if on_step:
            on_step(retry_step)
        if ok:
            # Learn playbook
            try:
                from osagent.agent.learned_playbooks import record_playbook

                record_playbook(
                    domain=domain,
                    error_class=error_class,
                    repairs=repairs_applied,
                    packages=packages,
                )
            except Exception:
                pass
            try:
                from osagent.agent.learned_intents import record_learned

                if packages:
                    phrase = (
                        f"install {' '.join(packages)}"
                        if "install" in domain
                        else f"uninstall {' '.join(packages)}"
                    )
                    tool_id = (
                        "linux.packages.install"
                        if "install" in domain
                        else "linux.packages.remove"
                    )
                    record_learned(
                        phrase,
                        tool_id,
                        {"packages": " ".join(packages), "max_tries": 10},
                        source="debug_loop",
                    )
            except Exception:
                pass
            return DebugReport(
                ok=True,
                message=f"Fixed ({error_class}) after {n} debug step(s): {msg}",
                error_class=error_class,
                steps=steps,
                repairs_applied=repairs_applied,
                data=last_data,
            )

        # Reclassify if error shape changed
        new_class = classify_error(msg, diagnosis=observe_package_failure())
        if new_class != error_class:
            error_class = new_class
            plan = repairs_for(error_class, domain=domain, packages=packages)
            repair_idx = 0

    hint = ""
    if error_class == "low_space":
        hint = (
            " Persistence looks full — free space or enlarge Ventoy reserved "
            "space (16GB recommended), then reboot into PicoSoul (persistence)."
        )
    return DebugReport(
        ok=False,
        message=(
            f"Debug loop exhausted ({max_steps} steps), class={error_class}. "
            f"Last error: {(last_msg or '')[:400]}.{hint}"
        ),
        error_class=error_class,
        steps=steps,
        repairs_applied=repairs_applied,
        data=last_data,
    )


def report_to_dict(report: DebugReport) -> dict[str, Any]:
    return {
        "ok": report.ok,
        "message": report.message,
        "error_class": report.error_class,
        "repairs_applied": report.repairs_applied,
        "steps": [
            {
                "n": s.n,
                "action": s.action,
                "ok": s.ok,
                "detail": s.detail[:300],
                "error_class": s.error_class,
            }
            for s in report.steps
        ],
        **(report.data or {}),
    }
