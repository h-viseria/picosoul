"""OS Agent entry point."""

from __future__ import annotations

import argparse
import sys
import threading
from typing import Any

from osagent import __version__
from osagent.agent.loop import Agent
from osagent.config import load_config
from osagent.model_download import ensure_local_model, model_available
from osagent.platform_info import platform_summary, resolve_platform
from osagent.providers.deferred import DeferredLLMProvider
from osagent.providers.factory import create_provider_flexible
from osagent.providers.local_llama import LocalLlamaProvider
from osagent.tools.registry import build_registry
from osagent.voice import VoiceSession, is_start_audio_command, is_stop_audio_command


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="osagent", description="Desktop OS Agent")
    p.add_argument("--version", action="store_true", help="Print version and exit")
    p.add_argument("--config", type=str, default=None, help="Path to config.toml")
    p.add_argument(
        "--once",
        type=str,
        default=None,
        help="Run a single prompt and exit (non-interactive)",
    )
    p.add_argument(
        "--list-tools",
        action="store_true",
        help="List registered tools for this platform and exit",
    )
    p.add_argument(
        "--download-model",
        action="store_true",
        help="Download the configured local GGUF if missing (no prompt)",
    )
    p.add_argument(
        "--force-download-model",
        action="store_true",
        help="Re-download the configured local GGUF even if present",
    )
    p.add_argument(
        "--first-run",
        action="store_true",
        help="Re-run first-run app setup prompts (browser/office/PDF/VLC/photo)",
    )
    p.add_argument(
        "--skip-first-run",
        action="store_true",
        help="Skip first-run app setup prompts",
    )
    p.add_argument(
        "--remove-apps",
        action="store_true",
        help="Interactive uninstall for Brave/LibreOffice/VLC/PDF/photo (no LLM)",
    )
    p.add_argument(
        "--reload-payload",
        action="store_true",
        help="Remount picosoul-payload.squashfs and re-exec agent (no OS reboot)",
    )
    p.add_argument(
        "--update-payload",
        action="store_true",
        help="Check/download newer payload, remount, restart agent (no OS reboot)",
    )
    p.add_argument(
        "--setup-defaults",
        action="store_true",
        help="Show/edit default apps for file types (LibreOffice, ArtCraft, VLC, …)",
    )
    p.add_argument(
        "--sync-desktop-icons",
        action="store_true",
        help="Create Desktop icons for installed apps + LLM setup",
    )
    p.add_argument(
        "--settings",
        action="store_true",
        help="Open PicoSoul Settings HTML UI (LLM, apps, desktop)",
    )
    p.add_argument(
        "--settings-mcp",
        action="store_true",
        help="Run PicoSoul Settings MCP server on stdio",
    )
    p.add_argument(
        "--cloud",
        nargs="?",
        const="open",
        default=None,
        metavar="CMD",
        help="Cloud (Google Drive session): open|login|logout|status",
    )
    p.add_argument(
        "--voice-toggle",
        action="store_true",
        help="Toggle voice listening on the running agent (Win+V)",
    )
    p.add_argument(
        "--gui",
        action="store_true",
        help="Minimal Tkinter search-bar UI (skips first-run, updates, default apps)",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.version:
        print(f"osagent {__version__}")
        return 0
    if args.voice_toggle:
        from osagent.voice.control import request_toggle

        return request_toggle()

    gui = bool(args.gui)
    if gui:
        args.skip_first_run = True

    # Backspace / arrows / history for every interactive prompt in this process
    try:
        from osagent.tty_edit import enable_line_editing

        enable_line_editing()
    except Exception:
        pass

    from pathlib import Path

    cfg = load_config(Path(args.config) if args.config else None)
    host = resolve_platform(cfg.agent.platform)
    tools = build_registry(host)

    # Repair fonts/tmp so Brave/Chromium does not spam this terminal
    from osagent.platform_info import HostOS

    if host == HostOS.LINUX:
        try:
            from osagent.tools.web_open import _repair_linux_browser_env

            _repair_linux_browser_env()
        except Exception:
            pass
        try:
            from osagent.apt_retry import ensure_dpkg_admin

            ensure_dpkg_admin()
        except Exception:
            pass

    if args.list_tools:
        print(f"Platform: {host.value}")
        for tool in tools.list_tools():
            print(f"  {tool.id}  [{tool.confirm.value}]  {tool.description}")
        return 0

    if not gui:
        print(f"osagent {__version__} | {platform_summary()}")
        print(f"platform catalog: {host.value}")
        print(f"llm.provider: {cfg.llm.provider}")

    if gui:
        from osagent.first_run import session_ready

        if not session_ready():
            print(
                "First-time setup is not finished. Open PicoSoul - advanced.",
                file=sys.stderr,
            )
            return 2

    if args.setup_defaults:
        from osagent.defaults_apps import interactive_setup

        interactive_setup()
        return 0

    if args.remove_apps:
        from osagent.first_run import run_uninstall_apps_setup

        run_uninstall_apps_setup(host=host)
        return 0

    if args.reload_payload:
        from osagent.payload_update import remount_payload, reexec_agent

        if not remount_payload():
            return 1
        # Drop the flag so the restarted agent does not loop
        rest = [
            a
            for a in (argv if argv is not None else sys.argv[1:])
            if a != "--reload-payload"
        ]
        reexec_agent(rest)
        return 0

    if args.update_payload:
        from osagent.payload_update import offer_payload_update

        offer_payload_update(reexec=True)
        return 0

    if args.sync_desktop_icons:
        from osagent.desktop_icons import sync_desktop_icons

        paths = sync_desktop_icons(quiet=False)
        print(f"Desktop icons updated ({len(paths)}).")
        return 0

    if args.settings_mcp:
        from osagent.settings.mcp_server import run_stdio

        run_stdio()
        return 0

    if args.settings:
        from osagent.settings.__main__ import main as settings_main

        return settings_main(["--serve-only"])

    if args.cloud is not None:
        from osagent.cloud_drive import main as cloud_main

        cmd = str(args.cloud or "open").strip() or "open"
        return cloud_main([cmd])

    # Wi‑Fi (if offline) + optional apps — before any LLM/model work
    if args.once is None:
        from osagent.first_run import ensure_network_interactive, run_first_run_setup
        from osagent.platform_info import HostOS

        if host == HostOS.LINUX:
            try:
                from osagent.home_layout import ensure_home_layout

                ensure_home_layout(quiet=True)
            except Exception:
                pass

        if host == HostOS.LINUX and not args.skip_first_run:
            # Persistence first (may reboot); then drivers → Wi‑Fi → apps
            from osagent.drivers_setup import (
                offer_offline_driver_install,
                offer_online_firmware_install,
                print_offline_driver_help,
            )
            from osagent.first_run import offer_persistence_setup
            from osagent.payload_update import offer_payload_update

            if offer_persistence_setup():
                return 0
            # USB PicoSoul/drivers/*.deb before Wi‑Fi (may fix firmware)
            offer_offline_driver_install(force=bool(args.first_run))
            online = ensure_network_interactive()
            if online:
                offer_online_firmware_install(force=bool(args.first_run))
            else:
                print_offline_driver_help()
            # Optional: overwrite persistent squashfs; remount + agent restart (no OS reboot)
            offer_payload_update()
        if not args.skip_first_run:
            run_first_run_setup(
                host=host,
                fr=cfg.first_run,
                force=bool(args.first_run),
            )
            if host == HostOS.LINUX and not gui:
                from osagent.first_run import mark_session_ready

                mark_session_ready()

    # --once with a deterministic intent: run the tool without starting an LLM
    # (useful for WSL smoke tests before llama-server is wired)
    if args.once is not None:
        from osagent.agent.intents import match_intent

        intent = match_intent(args.once, host=host)
        if intent and tools.get(intent.tool_id):
            print(f"intent: {intent.label} → {intent.tool_id}")
            tr = tools.run(
                intent.tool_id,
                intent.args,
                confirm_destructive=cfg.agent.confirm_destructive,
            )
            print(tr.message)
            return 0 if tr.ok else 1

    # Optional forced download (CLI flags only) — never block the session on decline
    if cfg.llm.provider == "local" and (
        args.download_model or args.force_download_model
    ):
        ok = ensure_local_model(
            cfg,
            force_download=args.force_download_model,
            auto_yes=True,
        )
        if not ok:
            print(
                "Model download failed — continuing in intent-only mode.",
                file=sys.stderr,
            )

    provider: Any = create_provider_flexible(cfg)
    if not gui:
        print(f"llm: {provider.describe()}")
        if isinstance(provider, DeferredLLMProvider):
            print(
                "Intent commands work now (install, find, disk, …). "
                "LLM chat waits until a model/API is configured "
                "(Desktop → LLM setup, or type 'download model')."
            )

    # Persistent app/device inventory — build on first run, enrich afterward
    if getattr(cfg.agent, "inventory_on_startup", True):
        try:
            from osagent.inventory import get_inventory

            inv = get_inventory()
            st = inv.status()

            def _inv_progress(msg: str) -> None:
                if not gui:
                    print(f"  [inventory] {msg}")

            if inv.needs_build():
                if not gui:
                    print(
                        f"Building system inventory in background → {st['path']} "
                        "(apps, defaults, devices, capabilities)…"
                    )
                inv.ensure_built_async(
                    force=True,
                    tool_specs=[
                        {"id": t.id, "description": t.description or ""}
                        for t in tools.list_tools()
                    ],
                    on_progress=_inv_progress,
                )
            elif inv.needs_capabilities():
                if not gui:
                    print(
                        f"inventory: {st.get('apps_count', 0)} apps — "
                        "caching hardware/app capabilities in background…"
                    )
                inv.ensure_built_async(on_progress=_inv_progress)
            else:
                caps = st.get("capabilities") or {}
                if not gui:
                    print(
                        f"inventory: {st.get('apps_count', 0)} apps, "
                        f"{caps.get('supported_settings', 0)} hardware settings, "
                        f"{caps.get('installed_known_apps', 0)} app command profiles "
                        f"(built {st.get('built_at')}) @ {st['path']}"
                    )
        except Exception as exc:  # noqa: BLE001
            if not gui:
                print(f"inventory: unavailable ({exc})")

    agent = Agent(cfg, provider, tools, host.value)

    # Reap stuck Settings / LLM setup / PicoSurf background copies
    try:
        from osagent.helper_watchdog import start_helper_watchdog

        start_helper_watchdog(interval_sec=40.0)
    except Exception as exc:  # noqa: BLE001
        if not gui:
            print(f"helper-watchdog: not started ({exc})")

    try:
        if args.once is not None:
            print(agent.handle_user(args.once))
            return 0

        if not cfg.agent.interactive:
            print("Interactive mode disabled (agent.interactive = false).")
            return 0

        from osagent.agent_lock import acquire_agent_lock, release_agent_lock

        if not acquire_agent_lock():
            msg = "PicoSoul is already running. Close it, or use the open window."
            if gui:
                try:
                    import tkinter as tk
                    from tkinter import messagebox

                    _r = tk.Tk()
                    _r.withdraw()
                    messagebox.showinfo("PicoSoul", msg)
                    _r.destroy()
                except Exception:
                    print(msg, file=sys.stderr)
            else:
                print(msg)
            return 1

        if not gui:
            print(
                "Type a command (or 'quit'). "
                "Intent actions work without an LLM. "
                "Voice: Win+V or 'start audio' / 'stop audio' "
                "(Moonshine local or cloud STT; apt: libportaudio2)."
            )
        agent_lock = threading.Lock()
        voice: VoiceSession | None = None
        telegram = None
        if cfg.voice.enabled:
            voice = VoiceSession(
                model_path=cfg.voice.model_path,
                model_url=cfg.voice.model_url,
                sample_rate=cfg.voice.sample_rate,
                device=cfg.voice.device,
            )
            provider_name = (cfg.voice.provider or "local").strip().lower()
            engine = (cfg.voice.local_engine or "moonshine").strip().lower()
            if provider_name not in {"cloud", "api"} and engine != "vosk":
                try:
                    from osagent.voice.moonshine_local import start_moonshine_preload

                    if not gui:
                        print("[voice] loading Moonshine in the background…")
                    start_moonshine_preload(
                        model_name=cfg.voice.local_model or "small_streaming",
                        device=cfg.voice.device,
                        on_progress=(print if not gui else (lambda _m: None)),
                    )
                except Exception as exc:  # noqa: BLE001
                    if not gui:
                        print(f"[voice] Moonshine preload skipped ({exc})")

        def _activate_llm_now(*, interactive: bool = True) -> str:
            """Download/configure model and hot-swap provider on the agent."""
            nonlocal provider
            if cfg.llm.provider == "local":
                if model_available(cfg.llm.local.model_path):
                    print("Model file already present — starting local provider…")
                else:
                    ok = ensure_local_model(cfg, auto_yes=not interactive)
                    if not ok:
                        return (
                            "Model not downloaded. Intent commands still work. "
                            "Retry with 'download model' or use Desktop → LLM setup."
                        )
            if isinstance(provider, DeferredLLMProvider):
                if not provider.try_activate(interactive=interactive):
                    return (
                        "Could not start LLM. Intent commands still work. "
                        f"({provider.describe()})"
                    )
                provider = provider.inner or provider
            else:
                from osagent.providers.factory import create_provider_now

                fresh = create_provider_now(cfg, interactive=interactive)
                if fresh is None:
                    return "Could not start LLM. Intent commands still work."
                provider = fresh
            agent.provider = provider
            return f"LLM ready: {provider.describe()}"

        gui_bar: list[Any] = []

        def _ui_utterance(text: str) -> None:
            if gui_bar:
                gui_bar[0].display_utterance(text)

        def _ui_reply(text: str) -> None:
            if gui_bar:
                gui_bar[0].display_reply(text)

        # Optional Telegram DM channel (Settings → Telegram)
        try:
            from osagent.telegram_channel import (
                TelegramBridge,
                load_telegram_config,
                make_telegram_ask,
            )

            def _telegram_handle(text: str) -> str:
                if gui:
                    _ui_utterance(text)
                tg_cfg = load_telegram_config()
                prev_ask = agent._confirm_ask
                agent._confirm_ask = make_telegram_ask(
                    allow_destructive=bool(tg_cfg.allow_destructive)
                )
                try:
                    with agent_lock:
                        low = text.strip().lower()
                        if low in {
                            "download model",
                            "download llm",
                            "setup llm",
                            "setup model",
                            "enable llm",
                            "enable model",
                        }:
                            # Non-interactive: don't block on TTY prompts from Telegram
                            reply = _activate_llm_now(interactive=False)
                        else:
                            agent.remote_session = True
                            try:
                                reply = agent.handle_user(text)
                            finally:
                                agent.remote_session = False
                finally:
                    agent._confirm_ask = prev_ask
                if gui:
                    _ui_reply(reply)
                return reply

            telegram = TelegramBridge(
                on_message=_telegram_handle,
                on_log=(lambda m: None) if gui else (lambda m: print(f"  [{m}]", flush=True)),
            )
            if telegram.start():
                if not gui:
                    print(
                        "Telegram: listening for allowlisted DMs "
                        "(toggle in Settings → Telegram)."
                    )
            else:
                tg0 = load_telegram_config()
                if tg0.enabled and not gui:
                    print(
                        "Telegram: enabled but not ready "
                        "(token + allow_from required) — check Settings."
                    )
        except Exception as exc:  # noqa: BLE001
            if not gui:
                print(f"Telegram: not started ({exc})")
            telegram = None

        def _handle_text(text: str, *, interactive_llm: bool = True) -> str:
            low = text.strip().lower()
            if low in {
                "download model",
                "download llm",
                "setup llm",
                "setup model",
                "enable llm",
                "enable model",
            }:
                with agent_lock:
                    return _activate_llm_now(interactive=interactive_llm)
            with agent_lock:
                return agent.handle_user(text)

        def _run_utterance(text: str, *, source: str) -> None:
            prefix = f"[{source}] " if source else ""
            if source == "voice":
                print(f"\n{prefix}{text}")
            try:
                reply = _handle_text(text, interactive_llm=True)
                print(reply)
            except Exception as exc:  # noqa: BLE001
                print(f"Error: {exc}", file=sys.stderr)
            if source == "voice" and voice and voice.running:
                print("> ", end="", flush=True)

        def _on_voice_utterance(text: str) -> None:
            if gui:
                if gui_bar:
                    gui_bar[0].post(text, "voice")
                return
            _run_utterance(text, source="voice")

        def _on_voice_stopped() -> None:
            msg = "[voice] stopped — Win+V or type 'start audio' to listen again"
            if gui:
                _ui_reply(msg)
            else:
                print(msg)

        def _on_voice_error(exc: BaseException) -> None:
            msg = f"[voice] failed: {exc}"
            if gui:
                _ui_reply(msg)
            else:
                print(msg, file=sys.stderr)

        voice_ctl_lock = threading.Lock()

        def _start_listening() -> str:
            if voice is None or not cfg.voice.enabled:
                raise RuntimeError(
                    "Voice disabled. Set [voice] enabled=true and install "
                    "requirements-voice.txt (moonshine-voice, sounddevice)."
                )
            if voice.running:
                return "already listening"
            voice.start(
                _on_voice_utterance,
                on_stopped=_on_voice_stopped,
                on_error=_on_voice_error,
            )
            if not gui:
                print(
                    "Audio started. Speak commands; Win+V or say "
                    "'stop audio' when done."
                )
            return "listening"

        def _stop_listening() -> str:
            if voice is None or not voice.running:
                return "not running"
            voice.stop()
            return "stopped"

        def _voice_command(cmd: str) -> str:
            with voice_ctl_lock:
                if cmd == "status":
                    return "ok listening" if voice is not None and voice.running else "ok idle"
                if cmd == "start":
                    return "ok " + _start_listening()
                if cmd == "stop":
                    return "ok " + _stop_listening()
                if voice is not None and voice.running:
                    return "ok " + _stop_listening()
                return "ok " + _start_listening()

        control = None
        try:
            from osagent.voice.control import ensure_desktop_hotkey, start_control_server

            control = start_control_server(_voice_command)
            try:
                ensure_desktop_hotkey()
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001
            if not gui:
                print(f"[voice] Win+V control not started ({exc})", file=sys.stderr)

        try:
            if gui:
                from osagent.gui_bar import SearchBar

                def _gui_handle(text: str, source: str) -> str | None:
                    low = text.strip().lower()
                    if low in {"/tools", "list tools"}:
                        return "\n".join(f"  {tool.id}" for tool in tools.list_tools())
                    if is_start_audio_command(text):
                        try:
                            with voice_ctl_lock:
                                if voice is not None and voice.running:
                                    return "Already listening. Win+V or type 'stop audio' to stop."
                                _start_listening()
                            return "Listening.."
                        except Exception as exc:  # noqa: BLE001
                            return f"Could not start audio: {exc}"
                    if is_stop_audio_command(text):
                        with voice_ctl_lock:
                            if voice is None or not voice.running:
                                return "Audio is not running."
                            _stop_listening()
                        return "Audio stopped."
                    try:
                        return _handle_text(text, interactive_llm=True)
                    except Exception as exc:  # noqa: BLE001
                        return f"Error: {exc}"

                try:
                    bar = SearchBar(
                        handle_line=_gui_handle,
                        voice_running=lambda: bool(voice is not None and voice.running),
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"PicoSoul GUI failed to start ({exc}).", file=sys.stderr)
                    return 1
                gui_bar.append(bar)
                agent._confirm_ask = bar._gui_input
                bar.run()
                return 0

            while True:
                try:
                    line = input("> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if not line:
                    continue
                if line.lower() in {"quit", "exit", "/bye", ":q"}:
                    break
                if line.lower() in {"/tools", "list tools"}:
                    for tool in tools.list_tools():
                        print(f"  {tool.id}")
                    continue

                if is_start_audio_command(line):
                    try:
                        with voice_ctl_lock:
                            if voice is not None and voice.running:
                                print("Already listening. Win+V or type 'stop audio' to stop.")
                            else:
                                _start_listening()
                    except Exception as exc:  # noqa: BLE001
                        print(f"Could not start audio: {exc}", file=sys.stderr)
                    continue

                if is_stop_audio_command(line):
                    with voice_ctl_lock:
                        if voice is None or not voice.running:
                            print("Audio is not running.")
                        else:
                            _stop_listening()
                    continue

                _run_utterance(line, source="text")
        finally:
            if control is not None:
                try:
                    from osagent.voice.control import stop_control_server

                    stop_control_server()
                except Exception:
                    pass
            if voice is not None and voice.running:
                voice.stop()
            try:
                from osagent.voice.moonshine_local import close_moonshine

                close_moonshine()
            except Exception:
                pass
            if telegram is not None:
                try:
                    telegram.stop()
                except Exception:
                    pass
            try:
                release_agent_lock()
            except Exception:
                pass
        return 0
    finally:
        if isinstance(provider, DeferredLLMProvider):
            provider.shutdown()
        elif isinstance(provider, LocalLlamaProvider):
            provider.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
