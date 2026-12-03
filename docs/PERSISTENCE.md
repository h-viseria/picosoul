# PicoSoul USB persistence

Without persistence the live system uses a **RAM overlay**. File Manager shows roughly the ISO size (~1–2 GB), and **everything resets on reboot** (Wi‑Fi, apt Firefox, first-run answers).

Your 64 GB stick still has free space — it just is not formatted as a live-boot persistence volume yet.

## One-time setup (Rufus DD / hybrid ISO)

**Preferred:** on first agent launch it asks to create USB persistence — say
**Yes**, confirm the disk, then **Yes** to reboot. No need to type the sudo
command yourself.

**Manual** (same thing):

```bash
lsblk
# Identify the USB whole disk, e.g. /dev/sdb (NOT a partition like /dev/sdb1)
sudo picosoul-make-persistence /dev/sdb
sudo reboot
```

That creates an `ext4` partition labeled **`persistence`** with:

```text
/ union
```

so home, apt packages, NetworkManager Wi‑Fi, and `/var/lib/picosoul` survive reboot.

After creating the partition, reboot and choose **PicoSoul (persistence)** at the
boot menu (the default entry skips persistence to avoid first-boot mount noise
when no partition exists yet).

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

## Ventoy

Option A — **Ventoy persistence plugin** (img + label) so the live overlay persists.

Option B — put durable files on the **Ventoy data partition** (no overlay):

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

If the agent prints “no live persistence mount detected”, run `picosoul-make-persistence` and reboot.
