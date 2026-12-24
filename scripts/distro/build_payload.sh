#!/usr/bin/env bash
# Build PicoSoul agent payload as a squashfs image (separate from the thin ISO).
#
# Relocatable vendor/ via pip --target (NOT a CI venv). Live ISO uses Bookworm
# python3 + PYTHONPATH=vendor:src.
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

for c in python3 mksquashfs; do
  command -v "$c" >/dev/null 2>&1 || {
    log "Missing $c - install python3 python3-venv python3-pip squashfs-tools"
    exit 1
  }
done

mkdir -p "$OUT"
rm -rf "$WORK"
mkdir -p "$STAGE/src" "$STAGE/vendor"

log "staging agent into $STAGE"
rsync -a --exclude '__pycache__' --exclude '*.pyc' "$ROOT/src/" "$STAGE/src/"
rsync -a \
  --exclude 'config.local.toml' \
  --exclude 'inventory.json' \
  --exclude 'learned_intents.json' \
  --exclude 'models' \
  "$ROOT/config" "$STAGE/"

# Bake Cloud Google OAuth app credentials into the payload (read-only on live).
# Prefer CI/runtime env; else keep a local gitignored config/cloud_oauth.builtin.json.
# Never print secret values.
bake_cloud_oauth() {
  local dest="$STAGE/config/cloud_oauth.builtin.json"
  mkdir -p "$STAGE/config"
  if [[ -n "${PICOSOUL_GDRIVE_CLIENT_ID:-}" && -n "${PICOSOUL_GDRIVE_CLIENT_SECRET:-}" ]]; then
    python3 - "$dest" <<'PY'
import json, os, sys
from pathlib import Path
dest = Path(sys.argv[1])
cid = os.environ.get("PICOSOUL_GDRIVE_CLIENT_ID", "").strip()
secret = os.environ.get("PICOSOUL_GDRIVE_CLIENT_SECRET", "").strip()
dest.write_text(
    json.dumps({"client_id": cid, "client_secret": secret}, indent=2) + "\n",
    encoding="utf-8",
)
PY
    chmod 644 "$dest"
    log "Cloud OAuth client baked into payload (from env)"
    return 0
  fi
  if [[ -f "$dest" ]]; then
    log "Cloud OAuth client present in staged config (local file)"
    return 0
  fi
  if [[ -f "$ROOT/config/cloud_oauth.builtin.json" ]]; then
    cp -f "$ROOT/config/cloud_oauth.builtin.json" "$dest"
    chmod 644 "$dest"
    log "Cloud OAuth client copied from local config (not printed)"
    return 0
  fi
  log "WARN: no Cloud OAuth client — set PICOSOUL_GDRIVE_CLIENT_ID/SECRET or add config/cloud_oauth.builtin.json"
}

bake_cloud_oauth

if [[ ! -d "$STAGE/src/osagent" ]]; then
  log "ERROR: $STAGE/src/osagent missing after rsync"
  ls -la "$STAGE/src" || true
  exit 1
fi

# Prefer checked-in requirements; CI has often omitted root requirements-payload.txt
REQ=""
for cand in \
  "$ROOT/requirements-payload.txt" \
  "$ROOT/scripts/distro/requirements-payload.txt"
do
  if [[ -f "$cand" ]]; then
    REQ="$cand"
    break
  fi
done
if [[ -n "$REQ" ]]; then
  cp "$REQ" "$STAGE/requirements.txt"
  log "requirements: $REQ"
else
  log "WARN: requirements-payload.txt missing — using embedded payload defaults (incl. voice)"
  printf '%s\n' \
    '# Runtime deps baked into picosoul-payload.squashfs (Linux live).' \
    'httpx>=0.27.0' \
    'tomli>=2.0.1; python_version < "3.11"' \
    '# Voice / "start audio" (needs ISO package libportaudio2 for PortAudio)' \
    'moonshine-voice>=0.1.5' \
    'sounddevice>=0.4.6' \
    'vosk>=0.3.44' \
    >"$STAGE/requirements.txt"
fi
cat "$STAGE/requirements.txt"
# NOTE: do not use [= inside grep char class — POSIX treats [= as equivalence class
if ! grep -qiE '^[[:space:]]*moonshine-voice([><=!]|[[:space:]]|$)' "$STAGE/requirements.txt"; then
  log "ERROR: requirements must list moonshine-voice (voice / start audio)"
  exit 1
fi
if ! grep -qiE '^[[:space:]]*sounddevice([><=!]|[[:space:]]|$)' "$STAGE/requirements.txt"; then
  log "ERROR: requirements must list sounddevice (voice / start audio)"
  exit 1
fi

mkdir -p "$STAGE/config"
printf '%s\n' \
  '# PicoSoul payload overrides (1.5B default — 4B is too slow on E1/4GB)' \
  '[llm.local]' \
  'model_name = "Qwen2.5-1.5B-Instruct (Q4_K_M)"' \
  'model_path = "/var/lib/picosoul/models/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"' \
  'download_url = "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"' \
  'download_on_missing = true' \
  'extra_args = "-c 4096 -ngl 0 -t 2"' \
  '' \
  '[first_run]' \
  'enabled = true' \
  'ask_browser = true' \
  'ask_office = true' \
  'ask_pdf = true' \
  '' \
  '[voice]' \
  'enabled = true' \
  'provider = "local"' \
  'local_engine = "moonshine"' \
  'local_model = "small_streaming"' \
  'model_path = "/var/lib/picosoul/models/vosk-model-small-en-us-0.15"' \
  'model_url = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"' \
  >"$STAGE/config/config.local.toml"

VERSION="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || true)"
if [[ -z "$VERSION" ]]; then
  VERSION="local-$(date -u +%Y%m%d%H%M%S)"
fi
BUILT_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '%s\n' "$VERSION" >"$STAGE/VERSION"
printf 'vendor\n' >"$STAGE/LAYOUT"

# Bookworm live uses python3.11 — build wheels for that ABI, not Ubuntu's latest (3.14).
PY_BUILD=""
for cand in python3.11 python3.12 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    ver="$("$cand" -c 'import sys; print("%d.%d"%sys.version_info[:2])')"
    log "candidate $cand → $ver"
    # Prefer 3.11 (Bookworm); accept 3.12; avoid 3.13+ for vosk wheels
    case "$ver" in
      3.11|3.12) PY_BUILD="$cand"; break ;;
      3.10) PY_BUILD="$cand" ;; # fallback
    esac
  fi
done
if [[ -z "$PY_BUILD" ]]; then
  PY_BUILD="python3"
  log "WARN: no python3.11/3.12 found — using $PY_BUILD (vosk may lack wheels)"
fi
log "build python: $PY_BUILD ($("$PY_BUILD" -c 'import sys; print(sys.version.split()[0])'))"

log "creating build venv for pip"
BUILD_VENV="$WORK/.build-venv"
"$PY_BUILD" -m venv "$BUILD_VENV"
"$BUILD_VENV/bin/python" -m pip install --upgrade pip
log "pip install --target vendor"
"$BUILD_VENV/bin/python" -m pip install --target "$STAGE/vendor" -r "$STAGE/requirements.txt"
find "$STAGE/vendor" -type d -name '__pycache__' -print0 2>/dev/null \
  | xargs -0r rm -rf || true

if [[ ! -d "$STAGE/vendor/httpx" ]] && [[ ! -f "$STAGE/vendor/httpx.py" ]]; then
  # httpx may be a namespace package folder
  if ! ls "$STAGE/vendor" | grep -qi '^httpx'; then
    log "ERROR: httpx not present under vendor/"
    ls -la "$STAGE/vendor" | head -50 || true
    exit 1
  fi
fi

export PYTHONPATH="$STAGE/vendor:$STAGE/src"
# Smoke with the same interpreter that built the wheels
"$BUILD_VENV/bin/python" -c "import httpx, osagent; print('smoke OK', httpx.__version__)"
# Voice: moonshine-voice + sounddevice. Do NOT import sounddevice here:
# it initializes PortAudio and fails in CI (no PulseAudio).
"$BUILD_VENV/bin/python" - <<'PY'
import importlib.util

for name in ("moonshine_voice", "sounddevice"):
    spec = importlib.util.find_spec(name)
    if spec is None:
        raise SystemExit(f"missing module on PYTHONPATH: {name}")
    print(f"found {name}: {getattr(spec, 'origin', spec)}")

import moonshine_voice
print("voice OK moonshine", getattr(moonshine_voice, "__version__", "?"), "+ sounddevice packaged")
PY
unset PYTHONPATH

mkdir -p "$STAGE/venv/bin"
printf '%s\n' \
  '#!/bin/sh' \
  'ROOT="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"' \
  'export PYTHONPATH="${ROOT}/vendor:${ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"' \
  'exec /usr/bin/python3 "$@"' \
  >"$STAGE/venv/bin/python"
chmod +x "$STAGE/venv/bin/python"
ln -sf python "$STAGE/venv/bin/python3"
# Shim uses Bookworm /usr/bin/python3 — only import pure/abi3 modules here
"$STAGE/venv/bin/python" -c "import httpx, osagent; print('shim OK', httpx.__version__)" \
  || log "WARN: shim smoke with system python3 failed (ok if host ≠ Bookworm)"

MANIFEST="$OUT/picosoul-payload.manifest.json"
printf '%s\n' \
  '{' \
  "  \"name\": \"picosoul-payload\"," \
  "  \"version\": \"${VERSION}\"," \
  "  \"built_at\": \"${BUILT_AT}\"," \
  "  \"min_iso\": ${MIN_ISO}," \
  "  \"filename\": \"${PAYLOAD_NAME}\"," \
  "  \"layout\": \"vendor\"" \
  '}' \
  >"$MANIFEST"
cp -f "$MANIFEST" "$STAGE/manifest.json"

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
log "payload size bytes=$SIZE"
# Thin vendor payload (agent + httpx) compresses to ~600–800KB; empty/broken is <<100KB.
MIN_BYTES="${PICOSOUL_PAYLOAD_MIN_BYTES:-262144}"
if [[ "$SIZE" -lt "$MIN_BYTES" ]]; then
  log "ERROR: payload only ${SIZE} bytes (min ${MIN_BYTES}) - vendor deps missing"
  exit 1
fi

log "OK: $OUT/$PAYLOAD_NAME"
log "OK: $OUT/${PAYLOAD_NAME}.sha256"
log "OK: $MANIFEST"
ls -lh "$OUT/$PAYLOAD_NAME"
