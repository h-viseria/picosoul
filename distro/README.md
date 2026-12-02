# PicoSoul distro sources (checked in)

Debian **Bookworm** live-build configuration for a **thin live-only** USB image.
The OS Agent is **not** baked into the ISO; it ships as `picosoul-payload.squashfs`
(see [`../docs/PAYLOAD.md`](../docs/PAYLOAD.md)).

| Path | Role |
|------|------|
| `branding/` | Name, wallpaper placeholders, GRUB/syslinux splash notes |
| `live-build/` | `auto/`, package lists, hooks (autologin, bootstrap, branding) |
| `packages/` | Human-readable package groups mirrored into live-build lists |

Build entrypoints:

- `../scripts/distro/build_payload.sh` → `picosoul-payload.squashfs`
- `../scripts/distro/build_iso.sh` → thin `picosoul-*-amd64.iso`

Do **not** commit anything under `../out/`.
