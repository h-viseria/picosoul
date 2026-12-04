#!/bin/sh
# Dev / USB helper — same flow as live /usr/local/bin/picosoul-setup-llm
ROOT="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"
export PICOSOUL_STATE_DIR="${PICOSOUL_STATE_DIR:-$ROOT}"
export OSAGENT_MODELS_DIR="${OSAGENT_MODELS_DIR:-$ROOT/models}"
# Prefer live helper when present
if [ -x /usr/local/bin/picosoul-setup-llm ]; then
  exec /usr/local/bin/picosoul-setup-llm "$@"
fi
# Fallback: copy of live script when developing on the stick without new ISO
exec sh "$ROOT/distro/live-build/config/includes.chroot/usr/local/bin/picosoul-setup-llm" "$@"
