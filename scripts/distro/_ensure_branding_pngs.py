"""Ensure PicoSoul boot/desktop PNGs exist under expected names."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def write_png(path: Path, w: int, h: int, rgb: tuple[int, int, int] = (0x15, 0x65, 0xC0)) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    print(f"wrote {path} ({len(png)} bytes)")


def main() -> None:
    pc = ROOT / "distro/live-build/config/bootloaders/grub-pc"
    efi = ROOT / "distro/live-build/config/bootloaders/grub-efi"
    wall = (
        ROOT
        / "distro/live-build/config/includes.chroot/usr/share/picosoul/wallpaper.png"
    )
    splash = pc / "splash.png"

    # Always ensure valid PNGs exist (sync to GitHub often drops binaries)
    if not splash.is_file() or splash.stat().st_size < 100:
        write_png(splash, 640, 480)
    if not wall.is_file() or wall.stat().st_size < 100:
        write_png(wall, 1920, 1080)

    (pc / "live-theme").mkdir(parents=True, exist_ok=True)
    (efi / "live-theme").mkdir(parents=True, exist_ok=True)

    # Debian live-build expects splash next to live-theme (theme: ../splash.png)
    theme_src = pc / "live-theme/theme.txt"
    for dst in [
        efi / "grub.cfg",
        efi / "splash.png",
        efi / "live-theme/theme.txt",
        pc / "live-theme/splash.png",
        efi / "live-theme/splash.png",
    ]:
        src = {
            efi / "grub.cfg": pc / "grub.cfg",
            efi / "splash.png": splash,
            efi / "live-theme/theme.txt": theme_src,
            pc / "live-theme/splash.png": splash,
            efi / "live-theme/splash.png": splash,
        }[dst]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        print(f"synced {dst}")


if __name__ == "__main__":
    main()
