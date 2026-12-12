# PicoSoul: point XDG user dirs at simple $HOME folders (not /var /mnt)
if [ -n "${HOME:-}" ] && [ -d "$HOME" ]; then
  export XDG_DESKTOP_DIR="${XDG_DESKTOP_DIR:-$HOME/Desktop}"
  export XDG_DOWNLOAD_DIR="${XDG_DOWNLOAD_DIR:-$HOME/Downloads}"
  export XDG_DOCUMENTS_DIR="${XDG_DOCUMENTS_DIR:-$HOME/Documents}"
  export XDG_PICTURES_DIR="${XDG_PICTURES_DIR:-$HOME/Photos}"
  export XDG_VIDEOS_DIR="${XDG_VIDEOS_DIR:-$HOME/Videos}"
  export XDG_MUSIC_DIR="${XDG_MUSIC_DIR:-$HOME/Music}"
fi
# Ensure layout early (before desktop)
if [ -x /usr/local/bin/picosoul-ensure-home ]; then
  /usr/local/bin/picosoul-ensure-home >/dev/null 2>&1 || true
fi
