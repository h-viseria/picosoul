# Building the PicoSoul live ISO

**Goal:** plug-and-play USB (live + persistence), single user, autologin, no disk installer.  
**Base:** Debian 12 Bookworm · IceWM · NetworkManager · BlueZ · OS Agent (local LLM default).  
**Not in ISO:** GGUF models, Craft/LibreOffice/Firefox (first-run / later).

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
chmod +x scripts/distro/build_iso.sh
./scripts/distro/build_iso.sh
```

Outputs (gitignored):

| Path | Contents |
|------|----------|
| `out/iso/picosoul-*.iso` | Hybrid live ISO (Rufus / dd) |
| `out/iso/*.sha256` | Checksum |
| `out/work/` | live-build working tree |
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
- Runs `scripts/distro/build_iso.sh` on `ubuntu-latest`
- Uploads a short-lived **Actions artifact** (`picosoul-iso`)
- Always publishes/updates Release tag **`iso-latest`** with stable names:
  - `picosoul-amd64.iso`
  - `picosoul-amd64.iso.sha256`
- Tag pushes `iso-*` also create a **versioned** Release

Repo: https://github.com/h-viseria/picosoul

**Stable download (for opensource page):**

```text
https://github.com/h-viseria/picosoul/releases/latest/download/picosoul-amd64.iso
https://github.com/h-viseria/picosoul/releases/latest/download/picosoul-amd64.iso.sha256
```

Paste that into `opensource/picosoul/index.html` (e.g. the Alpha CTA). Re-running the ISO workflow refreshes the same URLs.

## USB boot (important)

This image is a Debian **iso-hybrid** (BIOS Syslinux + UEFI GRUB).

### Rufus (preferred for first test)

1. Download `picosoul-amd64.iso` and verify `.sha256`
2. Rufus → select the USB → select the ISO  
3. When prompted, choose **DD Image mode** (not ISO mode)  
4. Firmware: disable **Secure Boot** (and Fast Boot if present)  
5. Boot the USB entry named like `UEFI: …` if the laptop is UEFI  
6. If the screen stays black / GPU errors: at the boot menu pick **failsafe** / **nomodeset** (live-build failsafe entry)

### Ventoy

- Use **normal boot only** — never **Boot via memdisk** (that yields `Unable to find a medium containing a live file system`)
- Prefer UEFI boot of Ventoy
- If graphics fail, edit the kernel line once and add `nomodeset`

### Persistence

Default ISO no longer forces `persistence` on the cmdline (it confused Ventoy / empty sticks). Add persistence later with a labeled volume when needed.

### If you land in `(initramfs)`

```
ls /dev/sd*
blkid
mkdir /tmp/m && mount /dev/sdX1 /tmp/m && ls /tmp/m/live
```

You want to see `filesystem.squashfs`. If the file is missing, the USB write is wrong (rewrite with Rufus **DD**). If it is present but live-boot still fails, reboot and add `live-media=removable-usb`.

## Size target

Aim **~600–800 MB** ISO (agent + IceWM + drivers; **no** model). Model lands on USB persistence after first online launch.
