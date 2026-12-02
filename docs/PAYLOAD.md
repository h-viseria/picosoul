# PicoSoul payload (squashfs)

The live USB is split into two artifacts:

| Artifact | Role | Changes |
|----------|------|---------|
| `picosoul-amd64.iso` | Thin boot: desktop, Wi‑Fi, bootstrap | Rare |
| `picosoul-payload.squashfs` | Agent + venv + first-run logic | Often |

## Stable download URLs

- https://github.com/h-viseria/picosoul/releases/download/iso-latest/picosoul-amd64.iso
- https://github.com/h-viseria/picosoul/releases/download/iso-latest/picosoul-payload.squashfs
- https://github.com/h-viseria/picosoul/releases/download/iso-latest/picosoul-payload.squashfs.sha256
- https://github.com/h-viseria/picosoul/releases/download/iso-latest/picosoul-payload.manifest.json

## Boot flow

1. Thin ISO boots; optional persistence partition.
2. `picosoul-agent` runs `picosoul-bootstrap`.
3. Bootstrap looks for `/var/lib/picosoul/payload/picosoul-payload.squashfs` (or `PicoSoul/payload/` on USB).
4. If missing and online → download from `iso-latest`, verify SHA256, save on persistence.
5. Mount read-only at `/run/picosoul/payload` and start the agent.

## Update (persistent overwrite)

After Wi‑Fi, the agent asks **Check for PicoSoul payload update?**  
If a newer `manifest.json` version exists, it downloads beside the old file, verifies SHA256, atomically replaces the persistent squashfs, then asks to reboot. The running mount is not replaced live.

## Local / CI build

```bash
# Payload only (fast)
./scripts/distro/build_payload.sh

# Thin ISO (slow)
./scripts/distro/build_iso.sh
```

Actions → **Build PicoSoul ISO**:
- Always builds the payload.
- `build_iso` input (default true) also builds the ISO.
- Payload-only runs refresh squashfs assets without deleting the existing ISO on `iso-latest`.

## Layout inside the squashfs

```text
/opt/picosoul/
  src/
  config/
  venv/
  VERSION
  manifest.json
```

Writable data stays outside: `/var/lib/picosoul/{state,models,portable,payload}`.
