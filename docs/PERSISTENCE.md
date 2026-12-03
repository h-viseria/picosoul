# PicoSoul USB persistence

Without persistence the live system uses a **RAM overlay**. File Manager shows roughly the ISO size (~1–2 GB), and **everything resets on reboot** (Wi‑Fi, apt Firefox, first-run answers).

## One-time setup

**Preferred:** on first agent launch it asks to create USB persistence — say
**Yes**, confirm the disk, then **Yes** to reboot.

**Manual** (same thing):

```bash
lsblk
# Identify the USB whole disk, e.g. /dev/sdb (NOT a partition like /dev/sdb1)
sudo picosoul-make-persistence /dev/sdb
sudo reboot
```

### Rufus DD / hybrid ISO (free partition space)

Creates an `ext4` partition labeled **`persistence`** with:

```text
/ union
```

so home, apt packages, NetworkManager Wi‑Fi, and `/var/lib/picosoul` survive reboot.

After creating the partition, reboot and choose **PicoSoul (persistence)** at the
boot menu (the default entry skips persistence to avoid first-boot mount noise
when no partition exists yet).

### Ventoy (data partition fills the whole stick)

Typical Ventoy layout has **no unallocated space**, so a persistence *partition*
cannot be created. PicoSoul instead:

1. Creates `/picosoul-persistence.img` on the Ventoy data volume (default 4 GiB)
2. Writes `/ventoy/ventoy.json` mapping your PicoSoul ISO → that image
3. Creates `PicoSoul/{payload,state,portable,models}` for soft copies

Then:

1. Reboot into Ventoy and boot the PicoSoul ISO (backend auto-selected)
2. At GRUB choose **PicoSoul (persistence)**

Override image size: `PICOSOUL_PERSIST_IMG_MB=8192 sudo picosoul-make-persistence /dev/sdX`

## What becomes durable

| Item | Where |
|------|--------|
| Wi‑Fi connections | `/etc/NetworkManager/…` (via `/ union`) |
| apt Firefox / LibreOffice | system paths (via `/ union`) |
| Agent payload squashfs | `/var/lib/picosoul/payload/picosoul-payload.squashfs` |
| First-run state | `/var/lib/picosoul/first_run.json` (+ USB mirror) |
| Models | `/var/lib/picosoul/models/` |
| Portable Firefox tarball | `/var/lib/picosoul/portable/` |

Payload updates (agent prompt) overwrite the squashfs on disk; reboot to use the new file. See [PAYLOAD.md](PAYLOAD.md).

## Soft copies on Ventoy (no overlay)

Even without the persistence image, durable files can live on the Ventoy data partition:

```text
(Ventoy data)/
  picosoul-amd64.iso
  PicoSoul/
    payload/      # optional: picosoul-payload.squashfs (+ .sha256)
    portable/     # Firefox AppImage or extracted tarball
    state/        # first_run.json mirror
```

First-run prefers portable apps under `PicoSoul/portable/` and can download Mozilla’s Linux tarball there.

## Check persistence is active

```bash
ls /run/live/persistence 2>/dev/null
grep -w persistence /proc/cmdline
df -h /var/lib/picosoul
```

If the agent prints “no live persistence mount detected”, run `picosoul-make-persistence`, reboot, and pick **PicoSoul (persistence)**.
