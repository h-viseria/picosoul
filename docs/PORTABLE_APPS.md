# PicoSoul portable apps (Ventoy / USB)

First-run setup in the agent (**no LLM**) offers browser → office → PDF one by one.
Default answer is **No**. Prefer files on the USB; otherwise Debian `apt`.

## Ventoy layout (next to the ISO)

```text
(Ventoy data partition)/
  picosoul-amd64.iso
  PicoSoul/
    portable/
      Firefox-*.AppImage          # or mozilla firefox/ tarball with ./firefox
      LibreOffice-*.AppImage
    bundles/                      # optional alternate folder name (also scanned)
  portable/                       # also scanned at partition root
```

Env override: `PICOSOUL_PORTABLE_DIR=/path/to/folder`

Persistence copy (optional): `/var/lib/picosoul/portable/`

## What gets offered

| Step | Portable | apt fallback |
|------|----------|--------------|
| Browser | `*Firefox*.AppImage` or `firefox/firefox` tarball binary | `firefox-esr` |
| Office | `*LibreOffice*.AppImage` | `libreoffice-writer` `libreoffice-calc` `libreoffice-impress` `libreoffice-gtk3` |
| PDF | — | `evince` |

Portable hits are symlinked into `~/.local/bin` (`firefox`, `libreoffice`).
The agent also writes desktop launchers to `~/Desktop/` and
`~/.local/share/applications/` (shown via PCManFM desktop on IceWM).

Re-create icons for apps already installed:

```bash
picosoul-agent --first-run
```

## Where to get AppImages / tarball

- Firefox Linux tarball: [Mozilla download](https://www.mozilla.org/firefox/linux/) (extract → `firefox/firefox`)
- LibreOffice AppImage: community builds (e.g. LibreOffice fresh AppImage releases) — verify arch `x86_64`
- Or use apt on first boot when online (no USB bundles needed)

**Not used:** PortableApps.com (Windows / Wine only).

## Re-run prompts

```bash
picosoul-agent --first-run
picosoul-agent --skip-first-run
```

State file (mirrored when possible):

- `/var/lib/picosoul/first_run.json` (needs live **persistence** partition)
- `PicoSoul/state/first_run.json` on the USB data partition (Ventoy)
- `~/.config/picosoul/first_run.json` (ephemeral without persistence)

Without a persistence partition, apt installs, Wi‑Fi profiles, and the downloaded
agent payload reset on reboot. Use `sudo picosoul-make-persistence /dev/sdX` —
see [PERSISTENCE.md](PERSISTENCE.md). Agent payload details: [PAYLOAD.md](PAYLOAD.md).
