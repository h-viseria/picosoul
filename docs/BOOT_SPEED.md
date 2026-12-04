# Why Porteus feels faster (and how PicoSoul boots quicker)

## Why Porteus wins on a 4 GB AMD E1 laptop

| | **Porteus** | **PicoSoul (Debian live)** |
|--|-------------|----------------------------|
| Root FS | Tiny modular XZ modules | One large squashfs + initramfs |
| Init | Often lighter / OpenRC-style | **systemd** + live-boot + live-config |
| Desktop | Minimal WM stack | Xorg + IceWM + NM + PipeWire + agent |
| Firmware | Slim / targeted | Broad Wi‑Fi/GPU firmware set (USB-friendly) |
| Persistence | Optional modules | Overlay + optional **fsck** |

An AMD E1 + 4 GB + USB stick is storage- and CPU-bound. Copying/decompressing a Debian live root from a slow USB stick dominates boot time; Porteus simply moves less data.

## What we changed for faster boots

- Dropped kernel **`splash`** (Plymouth waits on slow GPUs/USB).
- **`persistence-fsck` is no longer on every persistence boot** (use Utilities → *persistence + fsck* after dirty shutdowns).
- Blacklist **TPM** modules that often stall on older AMD laptops.
- Desktop starts the agent **immediately** (no 1 s sleep); audio/Wi‑Fi start in the background.
- Mask **ModemManager** / Cups / Avahi when present.

Needs a rebuilt **ISO**.

## Things you can do on the stick (no rebuild)

1. Use a **USB 3** port and a faster flash drive (biggest win).
2. Prefer **Ventoy file boot** or a stick that isn’t struggling at USB 2 speeds.
3. Boot **PicoSoul (persistence)** only when you need saves; plain **PicoSoul** skips overlay setup.
4. After a bad reboot, use **Utilities → persistence + fsck** once, then normal persistence again.
5. In BIOS: disable unused **network boot / PXE** and long POST logos if available.

## Harder (future) wins

- Smaller squashfs (fewer firmware packages / X drivers for a “lite” ISO SKU).
- `zstd` compression + faster USB.
- Optional “lite” image without Blueman/PipeWire until first use.

PicoSoul will not match Porteus second-count on an E1; the goal is a usable Debian agent desktop with less wait than a stock live image.
