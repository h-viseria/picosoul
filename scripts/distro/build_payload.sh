#!/usr/bin/env bash
# Build PicoSoul agent payload as a squashfs image (separate from the thin ISO).
#
# Uses a relocatable vendor/ tree (pip --target), NOT a venv.
# CI Ubuntu Python ≠ Bookworm live Python; venvs break across 3.12 vs 3.11.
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
    log "Missing $c — install python3 + python3-pip + squashfs-tools"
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
[[ -f "$REQ" ]] || REQ="$ROOT/requirements.txt"
cp "$REQ" "$STAGE/requirements.txt"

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
echo "vendor" >"$STAGE/LAYOUT"

log "pip install --target vendor (relocatable; works on Bookworm python3)"
python3 -m pip install --upgrade pip
python3 -m pip install --target "$STAGE/vendor" -r "$STAGE/requirements.txt"
# Drop caches / junk
rm -rf "$STAGE/vendor"/*.dist-info/RECORD 2>/dev/null || true
find "$STAGE/vendor" -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true

export PYTHONPATH="$STAGE/vendor:$STAGE/src"
if ! python3 -c "import httpx, osagent; print('smoke OK', httpx.__version__)"; then
  log "ERROR: vendor tree missing httpx/osagent"
  ls -la "$STAGE/vendor" | head -40 || true
  exit 1
fi
unset PYTHONPATH

# Shim so older ISO wrappers (`exec …/venv/bin/python -m osagent`) still work.
# Real CI venvs break on Bookworm; this script uses live /usr/bin/python3 + vendor/.
mkdir -p "$STAGE/venv/bin"
cat >"$STAGE/venv/bin/python" <<'EOF'
#!/bin/sh
ROOT="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"
export PYTHONPATH="${ROOT}/vendor:${ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 "$@"
EOF
chmod +x "$STAGE/venv/bin/python"
ln -sf python "$STAGE/venv/bin/python3"
# Quick shim smoke (path as it will exist when mounted)
"$STAGE/venv/bin/python" -c "import httpx, osagent; print('shim OK', httpx.__version__)"

# Prefer Debian Bookworm python when docker is available (best wheel match)
if command -v docker >/dev/null 2>&1; then
  log "re-installing vendor wheels inside debian:bookworm for ABI match"
  docker run --rm \
    -v "$STAGE:/stage:rw" \
    -v "$REQ:/req.txt:ro" \
    debian:bookworm-slim \
    bash -lc '
      set -euo pipefail
      apt-get update -qq
      DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-pip ca-certificates >/dev/null
      rm -rf /stage/vendor
      mkdir -p /stage/vendor
      python3 -m pip install --upgrade pip -q
      python3 -m pip install --target /stage/vendor -r /req.txt
      PYTHONPATH=/stage/vendor:/stage/src python3 -c "import httpx, osagent; print(\"bookworm smoke\", httpx.__version__)"
    ' || log "WARN: docker bookworm rebuild skipped/failed — using host vendor tree"
fi

MANIFEST="$OUT/picosoul-payload.manifest.json"
cat >"$MANIFEST" <<EOF
{
  "name": "picosoul-payload",
  "version": "${VERSION}",
  "built_at": "${BUILT_AT}",
  "min_iso": ${MIN_ISO},
  "filename": "${PAYLOAD_NAME}",
  "layout": "vendor"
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

SIZE="$(wc -c <"$OUT/$PAYLOAD_NAME" | tr -d ' ')"
if [[ "$SIZE" -lt 1000000 ]]; then
  log "ERROR: payload only ${SIZE} bytes — vendor deps almost certainly missing"
  exit 1
fi

log "OK: $OUT/$PAYLOAD_NAME (${SIZE} bytes)"
log "OK: $OUT/${PAYLOAD_NAME}.sha256"
log "OK: $MANIFEST"
ls -lh "$OUT/$PAYLOAD_NAME"
