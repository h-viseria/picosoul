# OS Agent runtime

## Thin ISO (bootstrap only)

- python3 (optional helpers)
- ca-certificates, curl
- squashfs-tools
- tar, xz-utils, fuse3, libfuse2

Agent code + venv are **not** in the ISO.

## Payload (`picosoul-payload.squashfs`)

Built by `scripts/distro/build_payload.sh` → `src/` + relocatable `vendor/` (pip --target).
Mounted at `/run/picosoul/payload`; cached at `/var/lib/picosoul/payload/`.
Live ISO runs Bookworm `python3` with `PYTHONPATH=vendor:src` (not a CI venv).

GGUF models are **not** packaged; downloaded on first launch to persistence.
See `docs/PAYLOAD.md`.
