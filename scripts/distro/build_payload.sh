#!/usr/bin/env bash
# Build PicoSoul agent payload as a squashfs image (separate from the thin ISO).
#
# Uses a relocatable vendor/ tree (pip --target), NOT a venv.
# CI Ubuntu Python != Bookworm live Python; venvs break across 3.12 vs 3.11.
#
# Outputs:
#   out/iso/picosoul-payload.squashfs
#   out/iso/picosoul-payload.squashfs.sha256
#   out/iso/picosoul-payload.manifest.json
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
    log "Missing $c - install python3 + python3-pip + squashfs-tools"
    exit 1
  }
done

mkdir -p "$OUT"
rm -rf "$WORK"
mkdir -p "$STAGE/src" "$STAGE/vendor"

log "staging agent into $STAGE"
rsync -a \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  "$ROOT/src/" "$STAGE/src/"
rsync -a \
  --exclude 'config.local.toml' \
  --exclude 'inventory.json' \
  --exclude 'learned_intents.json' \
  --exclude 'models' \
  "$ROOT/config" "$STAGE/"

REQ="$ROOT/requirements-payload.txt"
if [[ ! -f "$REQ" ]]; then
  REQ="$ROOT/requirements.txt"
fi
cp "$REQ" "$STAGE/requirements.txt"

mkdir -p "$STAGE/config"
python3 -c "
from pathlib import Path
Path(r'''$STAGE/config/config.local.toml''').write_text(
'''# PicoSoul payload overrides (persistence: /var/lib/picosoul)
[llm.local]
model_path = \"/var/lib/picosoul/models/Qwen3.5-4B-Q4_K_M.gguf\"
download_on_missing = true

[first_run]
enabled = true
ask_browser = true
ask_office = true
ask_pdf = true
''', encoding='utf-8')
"

VERSION="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || true)"
if [[ -z "$VERSION" ]]; then
  VERSION="local-$(date -u +%Y%m%d%H%M%S)"
fi
BUILT_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '%s\n' "$VERSION" >"$STAGE/VERSION"
printf 'vendor\n' >"$STAGE/LAYOUT"

log "pip install --target vendor (relocatable)"
BUILD_VENV="$WORK/.build-venv"
python3 -m venv "$BUILD_VENV"
"$BUILD_VENV/bin/python" -m pip install --upgrade pip
"$BUILD_VENV/bin/python" -m pip install --target "$STAGE/vendor" -r "$STAGE/requirements.txt"
find "$STAGE/vendor" -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true

export PYTHONPATH="$STAGE/vendor:$STAGE/src"
python3 -c "import httpx, osagent; print('smoke OK', httpx.__version__)"
unset PYTHONPATH

# Shim so older ISO wrappers (exec .../venv/bin/python -m osagent) still work.
mkdir -p "$STAGE/venv/bin"
cat >"$STAGE/venv/bin/python" <<'SHIM'
#!/bin/sh
ROOT="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"
export PYTHONPATH="${ROOT}/vendor:${ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 "$@"
SHIM
chmod +x "$STAGE/venv/bin/python"
ln -sf python "$STAGE/venv/bin/python3"
"$STAGE/venv/bin/python" -c "import httpx, osagent; print('shim OK', httpx.__version__)"

# Optional Bookworm rebuild when Docker works
if command -v docker >/dev/null 2>&1; then
  log "trying debian:bookworm-slim vendor rebuild"
  docker run --rm \
    -v "$STAGE:/stage:rw" \
    -v "$REQ:/req.txt:ro" \
    debian:bookworm-slim \
    bash -c 'apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-pip ca-certificates >/dev/null && rm -rf /stage/vendor && mkdir -p /stage/vendor && python3 -m pip install --upgrade pip -q && python3 -m pip install --target /stage/vendor -r /req.txt && PYTHONPATH=/stage/vendor:/stage/src python3 -c "import httpx, osagent; print(\"bookworm smoke\", httpx.__version__)"' \
    || log "WARN: docker bookworm rebuild skipped - using host vendor tree"
fi

MANIFEST="$OUT/picosoul-payload.manifest.json"
python3 -c "
import json
from pathlib import Path
data = {
    'name': 'picosoul-payload',
    'version': '''$VERSION''',
    'built_at': '''$BUILT_AT''',
    'min_iso': int('''$MIN_ISO'''),
    'filename': '''$PAYLOAD_NAME''',
    'layout': 'vendor',
}
text = json.dumps(data, indent=2) + chr(10)
Path(r'''$MANIFEST''').write_text(text, encoding='utf-8')
Path(r'''$STAGE/manifest.json''').write_text(text, encoding='utf-8')
print('wrote manifest')
"

# Do not pack the throwaway build venv into the squashfs
rm -rf "$BUILD_VENV"

log "mksquashfs -> $OUT/$PAYLOAD_NAME"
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

SIZE="$(wc -c <"$OUT/$PAYLOAD_NAME" | tr -d ' ')"
if [[ "$SIZE" -lt 1000000 ]]; then
  log "ERROR: payload only ${SIZE} bytes - vendor deps almost certainly missing"
  exit 1
fi

log "OK: $OUT/$PAYLOAD_NAME (${SIZE} bytes)"
log "OK: $OUT/${PAYLOAD_NAME}.sha256"
log "OK: $MANIFEST"
ls -lh "$OUT/$PAYLOAD_NAME"
