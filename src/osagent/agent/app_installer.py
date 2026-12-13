"""
Application installer/uninstaller with debug_loop on failure.

Flow: attempt apt action → if fail, run debug_loop (classify → repair → retry)
until success or max_steps. Learns playbooks/intents when a repair succeeds.

Uninstall skips the debug loop when packages are already gone or the name is
unknown (missing_package) — that used to spam debug[1]…debug[10].
"""

from __future__ import annotations

from typing import Any, Callable

from osagent.tools.base import ToolResult


def _progress(msg: str, on_progress: Callable[[str], None] | None) -> None:
    if on_progress:
        try:
            on_progress(msg)
        except Exception:
            pass


def install_app(
    packages: list[str] | tuple[str, ...],
    *,
    max_tries: int = 3,
    max_debug_steps: int = 10,
    update_first: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> ToolResult:
    """
    Install packages. First shot uses apt_retry; on failure enters debug_loop
    which repairs (space, ESTALE logs, dpkg, locks, network) and retries.
    """
    pkgs = [p for p in (packages or []) if p]
    if not pkgs:
        return ToolResult(ok=False, message="No packages specified")

    from osagent.apt_retry import expand_packages, install_packages, report_to_dict

    pkgs = expand_packages(pkgs)
    if not pkgs:
        return ToolResult(ok=False, message="No valid package names")

    _progress(f"Installing: {', '.join(pkgs)}", on_progress)
    # Initial attempt — keep modest so debug_loop owns the long repair arc
    first_tries = max(1, min(3, int(max_tries)))
    try:
        report = install_packages(
            pkgs,
            max_tries=first_tries,
            no_recommends=True,
            update_first=update_first,
        )
    except OSError as exc:
        report_ok = False
        report_msg = f"OSError during apt install: {exc}"
        report_data: dict[str, Any] = {
            "packages": list(pkgs),
            "attempts": [],
            "diagnosis": [str(exc)],
        }
    else:
        report_ok = report.ok
        report_msg = report.message
        report_data = report_to_dict(report)

    if report_ok:
        return ToolResult(ok=True, message=report_msg, data=report_data)

    from osagent.agent.debug_loop import classify_error
    from osagent.apt_retry import likely_real_debian_packages

    err_class = classify_error(report_msg)
    # Typos → fail fast. Real Debian pkgs that "can't be located" → almost always
    # empty/cdrom apt sources on live USB — still run debug_loop (sources+update).
    if err_class == "missing_package" and not likely_real_debian_packages(pkgs):
        return ToolResult(
            ok=False,
            message=report_msg,
            data={**report_data, "error_class": "missing_package"},
        )

    _progress(
        f"Install failed — entering debug_loop ({report_msg[:160]})",
        on_progress,
    )

    from osagent.agent.debug_loop import report_to_dict as debug_to_dict
    from osagent.agent.debug_loop import run_debug_loop

    def _retry() -> tuple[bool, str, dict[str, Any]]:
        try:
            # WebKit needs several apt attempts after clean/update repairs
            tries = 3 if any("webkit" in p for p in pkgs) else 2
            r = install_packages(
                pkgs,
                max_tries=tries,
                no_recommends=True,
                update_first=True,
            )
            return r.ok, r.message, report_to_dict(r)
        except OSError as exc:
            return False, f"OSError: {exc}", {"packages": list(pkgs)}

    def _on_step(step: Any) -> None:
        _progress(
            f"debug[{step.n}] {step.action}: {(step.detail or '')[:160]}",
            on_progress,
        )

    dbg = run_debug_loop(
        domain="packages.install",
        retry_fn=_retry,
        initial_error=report_msg,
        packages=list(pkgs),
        max_steps=max_debug_steps,
        on_step=_on_step,
    )
    data = {
        **report_data,
        "debug": debug_to_dict(dbg),
        "error_class": dbg.error_class,
    }
    if dbg.ok:
        return ToolResult(ok=True, message=dbg.message, data=data)
    return ToolResult(
        ok=False,
        message=dbg.message,
        data=data,
    )


def uninstall_app(
    packages: list[str] | tuple[str, ...],
    *,
    max_debug_steps: int = 10,
    purge: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> ToolResult:
    """
    Remove packages via apt. On failure, debug_loop repairs then retries —
    except for missing/unknown packages (fail fast, no debug spam).
    """
    pkgs = [p for p in (packages or []) if p]
    if not pkgs:
        return ToolResult(ok=False, message="No packages specified")

    from osagent.apt_retry import (
        apt_env,
        apt_log_opts,
        apt_prefix,
        expand_packages,
        filter_installed_packages,
        is_missing_package_error,
        pkg_installed,
    )
    from osagent.tools.linux_exec import package_manager, run_cmd

    if package_manager() != "apt":
        return ToolResult(ok=False, message="Only apt is supported in this build")

    requested = expand_packages(list(pkgs))
    if not requested:
        return ToolResult(ok=False, message="No valid package names")

    installed = filter_installed_packages(requested)
    skipped = [p for p in requested if p not in installed]
    action = "purge" if purge else "remove"

    if not installed:
        _progress(
            f"Nothing to {action} (not installed): {', '.join(requested)}",
            on_progress,
        )
        return ToolResult(
            ok=True,
            message=f"Already not installed: {', '.join(requested)}",
            data={
                "packages": requested,
                "removed": [],
                "skipped": skipped or requested,
                "action": action,
            },
        )

    def _remove_once(targets: list[str]) -> tuple[bool, str, dict[str, Any]]:
        prefix = apt_prefix()
        try:
            from osagent.apt_retry import (
                apt_lists_corrupt_reason,
                apt_update_healthy,
                looks_like_corrupt_lists,
                repair_var_log_apt,
            )

            repair_var_log_apt()
            # Same MergeList break blocks remove/purge — heal indexes first
            if apt_lists_corrupt_reason():
                apt_update_healthy(force_lists_reset=True)
        except Exception:
            pass
        cmd = [
            *prefix,
            "apt-get",
            *apt_log_opts(),
            action,
            "-y",
            "--",
            *targets,
        ]
        code, out, err = run_cmd(cmd, timeout=900, env=apt_env())
        blob = ((err or "") + "\n" + (out or "")).strip()
        if looks_like_corrupt_lists(blob):
            try:
                from osagent.apt_retry import apt_update_healthy

                apt_update_healthy(force_lists_reset=True)
                code, out, err = run_cmd(cmd, timeout=900, env=apt_env())
                blob = ((err or "") + "\n" + (out or "")).strip()
            except Exception:
                pass
        ok = code == 0
        # apt sometimes exits non-zero when some names are unknown but others removed
        if not ok and is_missing_package_error(blob):
            still = [p for p in targets if pkg_installed(p)]
            if not still:
                ok = True
                blob = f"Removed (or already gone): {', '.join(targets)}"
        msg = (
            f"Removed: {', '.join(targets)}"
            if ok
            else (blob[-800:] or f"apt-get {action} failed (exit {code})")
        )
        return ok, msg, {"packages": targets, "action": action, "exit_code": code}

    _progress(f"Uninstalling ({action}): {', '.join(installed)}", on_progress)
    if skipped:
        _progress(f"Skipping (not installed): {', '.join(skipped)}", on_progress)

    ok, msg, data = _remove_once(installed)
    data = {
        **data,
        "requested": requested,
        "removed": installed if ok else [],
        "skipped": skipped,
    }
    if ok:
        return ToolResult(ok=True, message=msg, data=data)

    from osagent.agent.debug_loop import classify_error

    err_class = classify_error(msg)
    if err_class == "missing_package" or is_missing_package_error(msg):
        still = [p for p in installed if pkg_installed(p)]
        if not still:
            return ToolResult(
                ok=True,
                message=f"Already not installed: {', '.join(requested)}",
                data={**data, "error_class": "missing_package"},
            )
        return ToolResult(
            ok=False,
            message=msg,
            data={**data, "error_class": "missing_package", "still_installed": still},
        )

    _progress(f"Uninstall failed — entering debug_loop ({msg[:160]})", on_progress)

    from osagent.agent.debug_loop import report_to_dict as debug_to_dict
    from osagent.agent.debug_loop import run_debug_loop

    def _on_step(step: Any) -> None:
        _progress(
            f"debug[{step.n}] {step.action}: {(step.detail or '')[:160]}",
            on_progress,
        )

    def _retry() -> tuple[bool, str, dict[str, Any]]:
        targets = [p for p in installed if pkg_installed(p)]
        if not targets:
            return True, f"Already not installed: {', '.join(requested)}", data
        return _remove_once(targets)

    dbg = run_debug_loop(
        domain="packages.remove",
        retry_fn=_retry,
        initial_error=msg,
        packages=list(installed),
        max_steps=max_debug_steps,
        on_step=_on_step,
    )
    out_data = {**data, "debug": debug_to_dict(dbg), "error_class": dbg.error_class}
    if dbg.ok:
        return ToolResult(ok=True, message=dbg.message, data=out_data)
    return ToolResult(ok=False, message=dbg.message, data=out_data)
