# PicoSoul: refresh session stubs before startx (persistence-safe)
if [ "$(id -un 2>/dev/null)" = "picosoul" ] && [ -x /usr/local/bin/picosoul-sync-session ]; then
  /usr/local/bin/picosoul-sync-session >/dev/null 2>&1 || true
fi
