# PicoSoul drivers / firmware helpers

The agent offers two high-value paths (default answer is **No**):

## 1) Online (Wi‑Fi / Ethernet works)

After network is up, PicoSoul probes `dmesg` / `lspci` / `lsusb` for firmware
errors and missing wireless devices, then may suggest Debian packages such as:

- `firmware-iwlwifi`
- `firmware-realtek`
- `firmware-atheros`
- `firmware-brcm80211`
- `firmware-misc-nonfree`
- `firmware-amd-graphics`

Confirm to run `apt-get install`. Prefer a **persistence** volume so packages
survive reboot.

## 2) Offline (no Wi‑Fi)

Place `.deb` files on the Ventoy (or USB) data volume:

```text
PicoSoul/
  drivers/
    firmware-iwlwifi_….deb
    firmware-realtek_….deb
```

Also scanned: `/var/lib/picosoul/drivers/` (persistence).

On next boot the agent lists them and offers `dpkg -i`. Use this when the live
ISO cannot see Wi‑Fi because firmware is missing — download the debs on another
PC from [packages.debian.org](https://packages.debian.org/bookworm/) (Bookworm).

If offline and Wi‑Fi looks broken, the agent prints a short hardware hint and
the folder layout above.

## Re-run

```bash
picosoul-agent --first-run
```

State: `drivers_state.json` under `/var/lib/picosoul/` (and USB `PicoSoul/state/`).

## Not covered

- Black screen / no display → use GRUB **PicoSoul (safe graphics)**
- Proprietary NVIDIA blob (not auto-installed)
- Kernels newer than Bookworm for brand-new chips (may need backports later)
