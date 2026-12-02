# Building the PicoSoul live ISO

**Goal:** plug-and-play USB (live + persistence), single user, autologin, no disk installer.  
**Base:** Debian 12 Bookworm · IceWM · NetworkManager · BlueZ.  
**Split:** thin ISO (boot + Wi‑Fi + bootstrap) + `picosoul-payload.squashfs` (agent). See [PAYLOAD.md](PAYLOAD.md).  
**Branding:** GRUB title + entries say **PicoSoul**; blue welcome wallpaper; agent autostarts after payload mount.  
**Network:** Connect Wi‑Fi so bootstrap can download the payload (first boot) and first-run can install apps.  
**Not in ISO:** agent venv, GGUF models, Firefox, LibreOffice (payload / first-run / Ventoy portable — see [PORTABLE_APPS.md](PORTABLE_APPS.md)).

## Prerequisites (local)

- Linux x86_64 (native or Ubuntu WSL2 with enough disk)
- `sudo`, `git`, `curl`/`wget`
- Packages: `live-build`, `debootstrap`, `squashfs-tools`, `xorriso`, `isolinux`/`syslinux`, `dpkg-dev`

```bash
sudo apt-get update
sudo apt-get install -y debootstrap squashfs-tools xorriso \
  isolinux syslinux-common rsync dpkg-dev debian-archive-keyring
# Prefer Debian's live-build (not Ubuntu's) for Bookworm security mirrors:
LB_VER=$(wget -qO- https://deb.debian.org/debian/pool/main/l/live-build/ \
  | grep -oE 'live-build_[0-9][^\"<> ]+_all\.deb' | sort -u | tail -1)
wget -q "https://deb.debian.org/debian/pool/main/l/live-build/${LB_VER}" -O /tmp/"$LB_VER"
sudo dpkg -i /tmp/"$LB_VER" || sudo apt-get install -fy
```

On **Windows**, run the script from **WSL Ubuntu**, not PowerShell.

**Notes:**
- Ubuntu’s `live-build` generates invalid Bookworm security lines  
  (`security.debian.org bookworm/updates`). Always use Debian’s package in CI/local.
- Keep `--apt-indices true` during the build. With `false`, live-build may fetch
  only `Sources` and then fail with `Unable to locate package` for everything.
- Package lists and hooks must be **LF** (not Windows CRLF). A trailing `\r` on
  each package name makes apt look up `live-boot\r` and report
  `Unable to locate package`. CI/`build_iso.sh` strip CRLF; `.gitattributes`
  keeps `distro/**` as LF.

## Local build

From the repo root:

```bash
chmod +x scripts/distro/build_payload.sh scripts/distro/build_iso.sh
./scripts/distro/build_payload.sh   # agent squashfs (fast)
./scripts/distro/build_iso.sh       # thin live ISO (slow)
```

Outputs (gitignored):

| Path | Contents |
|------|----------|
| `out/iso/picosoul-payload.squashfs` | Agent payload |
| `out/iso/picosoul-payload.manifest.json` | Version metadata |
| `out/iso/picosoul-*.iso` | Thin hybrid live ISO (Rufus / dd) |
| `out/iso/*.sha256` | Checksums |
| `out/work/` | live-build / payload staging |
| `out/cache/` | Optional package cache |

Environment overrides:

```bash
PICOSOUL_OUT=out/iso \
PICOSOUL_WORK=out/work \
PICOSOUL_CACHE=out/cache \
./scripts/distro/build_iso.sh
```

## GitHub Actions

Workflow: `.github/workflows/build-picosoul-iso.yml`

- Trigger: `workflow_dispatch` or push tag `iso-*`
- Always builds `scripts/distro/build_payload.sh`
- Optionally builds ISO (`build_iso` input, default true; always on `iso-*` tags)
- Publishes/updates Release tag **`iso-latest`**:
  - `picosoul-payload.squashfs` (+ `.sha256`, `.manifest.json`)
  - `picosoul-amd64.iso` (+ `.sha256`) when ISO was built
- Payload-only runs do **not** delete the previous ISO on the release

Repo: https://github.com/h-viseria/picosoul

**Stable download (for opensource page):**

```text
https://github.com/h-viseria/picosoul/releases/latest/download/picosoul-amd64.iso
https://github.com/h-viseria/picosoul/releases/latest/download/picosoul-amd64.iso.sha256
https://github.com/h-viseria/picosoul/releases/latest/download/picosoul-payload.squashfs
https://github.com/h-viseria/picosoul/releases/latest/download/picosoul-payload.squashfs.sha256
```

Paste the ISO URL into `opensource/picosoul/index.html` (e.g. the Alpha CTA). Re-running the workflow refreshes the same URLs (payload every time; ISO when built).

## USB boot (important)

This image is a Debian **iso-hybrid** (BIOS Syslinux + UEFI GRUB).

### Rufus (preferred for first test)

1. Download `picosoul-amd64.iso` and verify `.sha256`
2. Rufus → select the USB → select the ISO  
3. When prompted, choose **DD Image mode** (not ISO mode)  
4. Firmware: disable **Secure Boot** (and Fast Boot if present)  
5. Boot the USB entry named like `UEFI: …` if the laptop is UEFI  
6. Prefer **PicoSoul** / **PicoSoul (safe graphics)** at the boot menu.
   If an older ISO still has `live-media-timeout=60` on the kernel line, **delete**
   that token before boot (it prevents live-boot from finding the USB).

### Ventoy (this is your current failure mode)

What you saw is normal:

1. Ventoy list → pick `picosoul-amd64.iso`
2. **Debian** menu → `Live` / `Live (failsafe)`  ← ISO’s own menu
3. Choosing **Live** without `findiso=` → `Unable to find a medium…`

Ventoy only opens the ISO; Debian still has to locate that `.iso` file on the
Ventoy data partition. You must add **`findiso=`** on the Debian menu line.

**Do this on the Debian Live / Failsafe screen:**

| Firmware | How to edit | What to append (space before it) |
|----------|-------------|----------------------------------|
| BIOS (Syslinux blue/grey menu) | Highlight **Live** → press **Tab** | `findiso=/picosoul-amd64.iso` → **Enter** |
| UEFI (GRUB menu) | Highlight **Live** → press **e** → go to the `linux` line | add `findiso=/picosoul-amd64.iso` → boot with **Ctrl+X** or **F10** |

- Path is on the **Ventoy stick**, not inside the ISO.
- If the file is in a folder, use that path, e.g. `findiso=/ISOs/picosoul-amd64.iso`.
- Never use Ventoy **memdisk** for this image.
- If the desktop never appears after a successful find, try **Live (failsafe)** + `findiso=…` (adds `nomodeset`).

Optional: put `ventoy/ventoy.json` on the stick to inject the same parameter
automatically (plugin syntax depends on Ventoy version; editing with Tab/`e` is
enough to confirm the image works).

### Persistence

The ISO boots with `persistence` on the cmdline. You still need a second
partition labeled **`persistence`** (ext4 + `persistence.conf`) or the stick
looks like ~1–2 GB and resets every boot. See [PERSISTENCE.md](PERSISTENCE.md)
and `sudo picosoul-make-persistence /dev/sdX`.

### If you land in `(initramfs)`

Run and note the output:

```
ls /dev/sd* /dev/nvme* 2>/dev/null
blkid
cat /boot.log | tail -50
```

Then try mounting candidates:

```
mkdir /tmp/m
mount /dev/sdb1 /tmp/m 2>/dev/null; ls /tmp/m /tmp/m/live 2>/dev/null
ls /tmp/m/*.iso 2>/dev/null
```

- No `/dev/sd*` at all → initramfs missing USB drivers (needs rebuilt ISO with USB modules).
- Ventoy stick shows a big FAT/exFAT + `.iso` file → add `findiso=/your.iso` and reboot.
- Rufus DD stick should show `live/filesystem.squashfs` on the ISO9660 volume; if missing, rewrite with **DD Image mode**.

## Size target

ISO size is mostly **kernel + Xorg + Wi‑Fi/GPU firmware** (often ~500–800 MB), not the agent.
The agent squashfs is only a few MB. Avoid `xserver-xorg-video-all` (pulls every driver).
Model lands on USB persistence after first online launch.
