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
when no partition exists yet). If persistence already exists and you boot the
plain **PicoSoul** entry, the agent detects the volume and will **not** offer to
create it again — it only reminds you to reboot into the persistence entry.

### Ventoy (data partition fills the whole stick)

Typical Ventoy layout has **no unallocated space**, and while you are **booted from
that same stick** Linux usually **cannot mount** the Ventoy data volume
(`VentoyPart` / device busy). Live `picosoul-make-persistence` will fail — that is
expected.

**Recommended — create persistence from Windows** (USB plugged into your PC):

```powershell
cd C:\projects\os   # or your clone
.\scripts\distro\setup_ventoy_persistence.ps1
# optional: -Drive E -SizeMB 8192
```

That writes `picosoul-persistence.img` + `ventoy\ventoy.json` onto the Ventoy volume
(needs **WSL** for `mkfs.ext4`).

**Alternative — no WSL:** reinstall Ventoy with **reserved space** (e.g. 8192 MB) via
Ventoy2Disk → Option → reserve space → install. Copy the PicoSoul ISO back, boot,
then `sudo picosoul-make-persistence /dev/sdX` creates a normal ext4
`persistence` partition in the free slot (no Ventoy mount required).

Then:

1. Reboot into Ventoy and boot the PicoSoul ISO (backend auto-selected if using the img)
2. At GRUB choose **PicoSoul (persistence)**

## What becomes durable

| Item | Where |
|------|--------|
| Wi‑Fi connections | `/etc/NetworkManager/…` (via `/ union`) |
| apt Firefox / LibreOffice | system paths (via `/ union`) |
| Agent payload squashfs | `/var/lib/picosoul/payload/picosoul-payload.squashfs` |
| First-run state | `/var/lib/picosoul/first_run.json` (+ USB mirror) |
| Models | `/var/lib/picosoul/models/` |
| Portable Firefox tarball | `/var/lib/picosoul/portable/` |
| Sideloaded driver `.deb`s | `PicoSoul/drivers/` on Ventoy (see [DRIVERS.md](DRIVERS.md)) |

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

After a dirty shutdown, prefer GRUB **Utilities → PicoSoul (persistence + fsck)** once (normal persistence boots skip fsck for speed).

## Repair: EXT4 aborted journal / remount read-only

After a payload update reboot (or power loss), the kernel may log:

```text
EXT4-fs error (device sdb3): Detected aborted journal
EXT4-fs (sdb3): Remounting filesystem read-only
```

That is the **persistence** volume (`LABEL=persistence`), not the ISO. Settings/apps freeze until repaired.

**Fix (keep your data when possible):**

1. Reboot → GRUB → **PicoSoul** (the entry *without* “persistence”).
2. Open a terminal and run:

```bash
sudo picosoul-repair-persistence
# same as: sudo fsck -y /dev/disk/by-label/persistence
sudo reboot
```

3. At GRUB choose **PicoSoul (persistence)**.

If `fsck` cannot repair it, recreate persistence (Wi‑Fi/apps/payload on that volume are lost; re-download payload after):

```bash
sudo picosoul-make-persistence /dev/sdX   # whole disk, e.g. sdb
sudo reboot
```

Newer ISOs run `persistence-fsck` on persistence boots and sync disks before update reboots to reduce this.
