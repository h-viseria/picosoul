#!/usr/bin/env python3
"""Generate PicoSoul wallpaper + GRUB theme background PNGs."""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WALLPAPER = (
    ROOT
    / "distro"
    / "live-build"
    / "config"
    / "includes.chroot"
    / "usr"
    / "share"
    / "picosoul"
    / "wallpaper.png"
)
GRUB_BACKGROUNDS = [
    ROOT
    / "distro"
    / "live-build"
    / "config"
    / "bootloaders"
    / "grub-efi"
    / "live-theme"
    / "background.png",
    ROOT
    / "distro"
    / "live-build"
    / "config"
    / "bootloaders"
    / "grub-pc"
    / "live-theme"
    / "background.png",
]
RGB = (0x15, 0x65, 0xC0)
W, H = 1920, 1080
# Tiny solid tile is enough for GRUB to scale (avoids null-bitmap bug)
GRUB_W, GRUB_H = 64, 64


def _png_bytes(width: int, height: int, rgb: tuple[int, int, int] = RGB) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _write_png(path: Path, width: int, height: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png_bytes(width, height))


def _png_branded(path: Path) -> bool:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return False

    img = Image.new("RGB", (W, H), RGB)
    draw = ImageDraw.Draw(img)

    def load_font(size: int) -> ImageFont.ImageFont:
        for p in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
        ):
            if Path(p).is_file():
                return ImageFont.truetype(p, size)
        return ImageFont.load_default()

    f1 = load_font(96)
    f2 = load_font(36)
    t1, t2 = "PicoSoul", "At your service"
    b1 = draw.textbbox((0, 0), t1, font=f1)
    b2 = draw.textbbox((0, 0), t2, font=f2)
    x1 = (W - (b1[2] - b1[0])) // 2
    y1 = H // 2 - 80
    x2 = (W - (b2[2] - b2[0])) // 2
    y2 = y1 + (b1[3] - b1[1]) + 28
    draw.text((x1, y1), t1, fill=(255, 255, 255), font=f1)
    draw.text((x2, y2), t2, fill=(227, 242, 253), font=f2)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return True


def main() -> int:
    if _png_branded(WALLPAPER):
        print(f"branded wallpaper -> {WALLPAPER} ({WALLPAPER.stat().st_size} bytes)")
    else:
        _write_png(WALLPAPER, W, H)
        print(
            f"solid wallpaper -> {WALLPAPER} ({WALLPAPER.stat().st_size} bytes) "
            "[Pillow missing]"
        )

    for path in GRUB_BACKGROUNDS:
        _write_png(path, GRUB_W, GRUB_H)
        print(f"grub background -> {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
