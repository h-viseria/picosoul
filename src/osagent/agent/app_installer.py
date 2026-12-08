"""
Application installer/uninstaller with debug_loop on failure.

Flow: attempt apt action → if fail, run debug_loop (classify → repair → retry)
until success or max_steps. Learns playbooks/intents when a repair succeeds.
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

    from osagent.apt_retry import install_packages, report_to_dict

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

    _progress(
        f"Install failed — entering debug_loop ({report_msg[:160]})",
        on_progress,
    )

    from osagent.agent.debug_loop import report_to_dict as debug_to_dict
    from osagent.agent.debug_loop import run_debug_loop

    def _retry() -> tuple[bool, str, dict[str, Any]]:
        try:
            r = install_packages(
                pkgs,
                max_tries=1,
                no_recommends=True,
                update_first=False,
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
    Remove packages via apt. On failure, debug_loop repairs then retries.
    """
    pkgs = [p for p in (packages or []) if p]
    if not pkgs:
        return ToolResult(ok=False, message="No packages specified")

    from osagent.apt_retry import apt_env, apt_log_opts, apt_prefix, expand_packages
    from osagent.tools.linux_exec import package_manager, run_cmd

    if package_manager() != "apt":
        return ToolResult(ok=False, message="Only apt is supported in this build")

    pkgs = expand_packages(list(pkgs))

    action = "purge" if purge else "remove"

    def _remove_once() -> tuple[bool, str, dict[str, Any]]:
        prefix = apt_prefix()
        cmd = [
            *prefix,
            "apt-get",
            *apt_log_opts(),
            action,
            "-y",
            "--",
            *pkgs,
        ]
        try:
            from osagent.apt_retry import repair_var_log_apt

            repair_var_log_apt()
        except Exception:
            pass
        code, out, err = run_cmd(cmd, timeout=900, env=apt_env())
        blob = ((err or "") + "\n" + (out or "")).strip()
        ok = code == 0
        msg = (
            f"Removed: {', '.join(pkgs)}"
            if ok
            else (blob[-800:] or f"apt-get {action} failed (exit {code})")
        )
        return ok, msg, {"packages": pkgs, "action": action, "exit_code": code}

    _progress(f"Uninstalling ({action}): {', '.join(pkgs)}", on_progress)
    ok, msg, data = _remove_once()
    if ok:
        return ToolResult(ok=True, message=msg, data=data)

    _progress(f"Uninstall failed — entering debug_loop ({msg[:160]})", on_progress)

    from osagent.agent.debug_loop import report_to_dict as debug_to_dict
    from osagent.agent.debug_loop import run_debug_loop

    def _on_step(step: Any) -> None:
        _progress(
            f"debug[{step.n}] {step.action}: {(step.detail or '')[:160]}",
            on_progress,
        )

    dbg = run_debug_loop(
        domain="packages.remove",
        retry_fn=_remove_once,
        initial_error=msg,
        packages=list(pkgs),
        max_steps=max_debug_steps,
        on_step=_on_step,
    )
    out_data = {**data, "debug": debug_to_dict(dbg), "error_class": dbg.error_class}
    if dbg.ok:
        return ToolResult(ok=True, message=dbg.message, data=out_data)
    return ToolResult(ok=False, message=dbg.message, data=out_data)
