"""Cloud (session Google Drive) tools for the agent."""

from __future__ import annotations

from osagent.tools.base import ConfirmLevel, Tool, ToolResult


def build_tools() -> list[Tool]:
    return [
        Tool(
            id="cloud.open",
            description=(
                "Open Cloud (Google Drive) for this session: sign in if needed, "
                "mount Drive, open the folder. Session-only — cleared on reboot."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_open,
            platforms=("linux",),
        ),
        Tool(
            id="cloud.logout",
            description=(
                "Sign out of Cloud: unmount Google Drive and wipe session tokens/cache."
            ),
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.ASK,
            handler=_logout,
            platforms=("linux",),
        ),
        Tool(
            id="cloud.status",
            description="Show Cloud mount status (signed in? mounted? paths).",
            parameters={"type": "object", "properties": {}},
            confirm=ConfirmLevel.NONE,
            handler=_status,
            platforms=("linux",),
        ),
    ]


def _open(_args: dict) -> ToolResult:
    from osagent.cloud_drive import connect_and_open, is_mounted, mount_point

    code = connect_and_open(force_login=False)
    if code == 0:
        return ToolResult(
            ok=True,
            message=f"Cloud ready → {mount_point()}"
            + (" (already mounted)" if is_mounted() else ""),
            data={"mount": str(mount_point()), "mounted": is_mounted()},
        )
    return ToolResult(
        ok=False,
        message="Cloud failed — need network, rclone, and Google sign-in.",
        data={"mount": str(mount_point())},
    )


def _logout(_args: dict) -> ToolResult:
    from osagent.cloud_drive import logout

    logout(wipe=True)
    return ToolResult(ok=True, message="Signed out of Cloud (session wiped).")


def _status(_args: dict) -> ToolResult:
    from osagent.cloud_drive import (
        config_path,
        find_rclone,
        is_mounted,
        is_signed_in,
        mount_point,
        oauth_configured,
        oauth_source,
        session_root,
    )

    mounted = is_mounted()
    token = is_signed_in()
    oauth_ok = oauth_configured()
    src = oauth_source() or "none"
    msg = (
        f"Cloud status\n"
        f"  oauth app= {'ready (baked-in)' if oauth_ok else 'MISSING (rebuild ISO)'}\n"
        f"  source   = {src}\n"
        f"  session  = {session_root()}\n"
        f"  signed in= {'yes' if token else 'no'}\n"
        f"  mounted  = {'yes' if mounted else 'no'}\n"
        f"  folder   = {mount_point()}\n"
        f"  rclone   = {find_rclone() or 'missing'}"
    )
    if not oauth_ok:
        msg += (
            "\n  Tip: add config/cloud_oauth.builtin.json and rebuild — "
            "nothing is stored on the USB for end users."
        )
    return ToolResult(
        ok=True,
        message=msg,
        data={
            "session": str(session_root()),
            "config": str(config_path()),
            "oauth_ready": oauth_ok,
            "oauth_source": src,
            "token": token,
            "mounted": mounted,
            "mount": str(mount_point()),
            "rclone": find_rclone(),
        },
    )
