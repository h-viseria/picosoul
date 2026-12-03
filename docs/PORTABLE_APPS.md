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

| Step | Options |
|------|---------|
| Browser | **Firefox** portable tarball / USB AppImage / `firefox-esr` apt, **or Brave** via official apt repo |
| Office | `*LibreOffice*.AppImage` or apt (`libreoffice-writer` …) |
| PDF | apt `evince` |

First-run asks which browser (Firefox vs Brave). Every successful app install
gets a desktop + applications-menu launcher (`~/Desktop/picosoul-*.desktop`).

Portable hits are symlinked into `~/.local/bin` (`firefox`, `libreoffice`, …).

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
