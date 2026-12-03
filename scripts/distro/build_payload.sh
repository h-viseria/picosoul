#!/usr/bin/env bash
# Build PicoSoul agent payload as a squashfs image (separate from the thin ISO).
#
# Outputs:
#   out/iso/picosoul-payload.squashfs
#   out/iso/picosoul-payload.squashfs.sha256
#   out/iso/picosoul-payload.manifest.json
#
# Usage (Linux / WSL / CI):
#   ./scripts/distro/build_payload.sh
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

OUT="${PICOSOUL_OUT:-$ROOT/out/iso}"
WORK="${PICOSOUL_PAYLOAD_WORK:-$ROOT/out/work/payload-root}"
STAGE="$WORK/opt/picosoul"
PAYLOAD_NAME="picosoul-payload.squashfs"
MIN_ISO="${PICOSOUL_MIN_ISO:-1}"

log() { printf '[picosoul-payload] %s\n' "$*"; }

if [[ "$(uname -s)" != "Linux" ]]; then
  log "ERROR: payload build must run on Linux (WSL or GitHub Actions)."
  exit 1
fi

need=(python3 mksquashfs)
for c in "${need[@]}"; do
  command -v "$c" >/dev/null 2>&1 || {
    log "Missing $c — install python3 + squashfs-tools"
    exit 1
  }
done

mkdir -p "$OUT"
rm -rf "$WORK"
mkdir -p "$STAGE"

log "staging agent into $STAGE"
rsync -a \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  "$ROOT/src" "$STAGE/"
rsync -a \
  --exclude 'config.local.toml' \
  --exclude 'inventory.json' \
  --exclude 'learned_intents.json' \
  --exclude 'models' \
  "$ROOT/config" "$STAGE/"

if [[ -f "$ROOT/requirements-payload.txt" ]]; then
  cp "$ROOT/requirements-payload.txt" "$STAGE/requirements.txt"
else
  cp "$ROOT/requirements.txt" "$STAGE/requirements.txt"
fi

# Live overrides (writable state stays outside the squashfs)
mkdir -p "$STAGE/config"
cat >"$STAGE/config/config.local.toml" <<'EOF'
# PicoSoul payload overrides (persistence: /var/lib/picosoul)
[llm.local]
model_path = "/var/lib/picosoul/models/Qwen3.5-4B-Q4_K_M.gguf"
download_on_missing = true

[first_run]
enabled = true
ask_browser = true
ask_office = true
ask_pdf = true
EOF

VERSION="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || true)"
if [[ -z "$VERSION" ]]; then
  VERSION="local-$(date -u +%Y%m%d%H%M%S)"
fi
BUILT_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "$VERSION" >"$STAGE/VERSION"

python3 -m venv "$STAGE/venv"
# shellcheck disable=SC1091
source "$STAGE/venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install -r "$STAGE/requirements.txt"
deactivate

# Prove httpx landed inside the venv (catches empty/broken installs)
export PYTHONPATH="$STAGE/src${PYTHONPATH:+:$PYTHONPATH}"
if ! "$STAGE/venv/bin/python" -c "import httpx; import osagent; print('smoke OK', httpx.__version__)"; then
  log "ERROR: venv missing httpx/osagent after pip install"
  find "$STAGE/venv" -maxdepth 5 -type d -name site-packages -print || true
  ls -la "$STAGE/venv/lib"/python*/site-packages 2>/dev/null | head -40 || true
  exit 1
fi

# Drop pip cache weight from the image (keep httpx/certs)
rm -rf "$STAGE/venv/lib"/python*/site-packages/pip \
  "$STAGE/venv/lib"/python*/site-packages/setuptools \
  "$STAGE/venv/bin/pip"* 2>/dev/null || true

"$STAGE/venv/bin/python" -c "import httpx; print('post-trim OK', httpx.__version__)"
unset PYTHONPATH

MANIFEST="$OUT/picosoul-payload.manifest.json"
cat >"$MANIFEST" <<EOF
{
  "name": "picosoul-payload",
  "version": "${VERSION}",
  "built_at": "${BUILT_AT}",
  "min_iso": ${MIN_ISO},
  "filename": "${PAYLOAD_NAME}"
}
EOF
cp -f "$MANIFEST" "$STAGE/manifest.json"

log "mksquashfs → $OUT/$PAYLOAD_NAME"
rm -f "$OUT/$PAYLOAD_NAME"
mksquashfs "$WORK" "$OUT/$PAYLOAD_NAME" \
  -comp xz -Xbcj x86 -b 256K -noappend -e lost+found

(
  cd "$OUT"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$PAYLOAD_NAME" >"${PAYLOAD_NAME}.sha256"
  else
    shasum -a 256 "$PAYLOAD_NAME" >"${PAYLOAD_NAME}.sha256"
  fi
)

log "OK: $OUT/$PAYLOAD_NAME"
log "OK: $OUT/${PAYLOAD_NAME}.sha256"
log "OK: $MANIFEST"
ls -lh "$OUT/$PAYLOAD_NAME"
