"""Resolve project / frozen-app directories and writable state locations."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    """Repo root in dev; folder containing the exe when frozen.

    On PicoSoul live, this is often the *read-only* squashfs payload root
    (/run/picosoul/payload/opt/picosoul). Prefer writable_state_dir() for
    anything that must be written.
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    # src/osagent/paths.py -> parents[2] == project root
    return Path(__file__).resolve().parents[2]


def src_root() -> Path:
    return project_root() / "src"


def external_dir() -> Path:
    return project_root() / "external"


def release_dir() -> Path:
    return project_root() / "release"


def config_dir() -> Path:
    """Prefer config next to the exe when frozen; else repo config/."""
    root = project_root()
    beside = root / "config"
    if beside.is_dir():
        return beside
    return root / "config"


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".osagent_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def writable_state_dir() -> Path:
    """
    Directory for inventory, learned intents, downloaded llama-server, etc.

    Order:
      PICOSOUL_STATE_DIR → /var/lib/picosoul → ~/.config/picosoul →
      ~/…/picosoul → /tmp/picosoul-state
    Never use the live squashfs payload mount.
    """
    candidates: list[Path] = []
    env = os.environ.get("PICOSOUL_STATE_DIR", "").strip()
    if env:
        candidates.append(Path(env))
    if os.name != "nt":
        candidates.append(Path("/var/lib/picosoul"))
    home = Path.home()
    candidates.append(home / ".config" / "picosoul")
    candidates.append(home / "picosoul")
    # Dev: writable data under repo when not on a RO mount
    root = project_root()
    if "/run/picosoul/payload" not in str(root).replace("\\", "/"):
        candidates.append(root / "data")
        candidates.append(root / "config")
    candidates.append(Path("/tmp") / "picosoul-state")

    for path in candidates:
        if _is_writable_dir(path):
            return path
    # Last resort
    fallback = Path("/tmp") / "picosoul-state"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def llama_bin_dir() -> Path:
    """Where to install/find downloaded llama-server on Linux live."""
    base = writable_state_dir() / "llama.cpp"
    base.mkdir(parents=True, exist_ok=True)
    return base
