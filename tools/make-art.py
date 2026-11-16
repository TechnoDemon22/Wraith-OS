#!/usr/bin/env python3
"""Draw the boot splashes, menu highlight and wallpaper from branding.env.

Pure Python (no Pillow needed on the build host): a tiny PNG encoder and a
5x7 pixel font, so the artwork always matches the OS name and colours.

usage: make-art.py --env branding.env --out VARIANT_DIR
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from branding import BrandingError, hex_to_rgb, load  # noqa: E402

# 5x7 glyphs, rows top to bottom, '#' = pixel on
FONT = {
    "A": ".###.|#...#|#...#|#####|#...#|#...#|#...#",
    "B": "####.|#...#|#...#|####.|#...#|#...#|####.",
    "C": ".###.|#...#|#....|#....|#....|#...#|.###.",
    "D": "####.|#...#|#...#|#...#|#...#|#...#|####.",
    "E": "#####|#....|#....|####.|#....|#....|#####",
    "F": "#####|#....|#....|####.|#....|#....|#....",
    "G": ".###.|#...#|#....|#.###|#...#|#...#|.###.",
    "H": "#...#|#...#|#...#|#####|#...#|#...#|#...#",
    "I": ".###.|..#..|..#..|..#..|..#..|..#..|.###.",
    "J": "..###|...#.|...#.|...#.|...#.|#..#.|.##..",
    "K": "#...#|#..#.|#.#..|##...|#.#..|#..#.|#...#",
    "L": "#....|#....|#....|#....|#....|#....|#####",
    "M": "#...#|##.##|#.#.#|#.#.#|#...#|#...#|#...#",
    "N": "#...#|#...#|##..#|#.#.#|#..##|#...#|#...#",
    "O": ".###.|#...#|#...#|#...#|#...#|#...#|.###.",
    "P": "####.|#...#|#...#|####.|#....|#....|#....",
    "Q": ".###.|#...#|#...#|#...#|#.#.#|#..#.|.##.#",
    "R": "####.|#...#|#...#|####.|#.#..|#..#.|#...#",
    "S": ".####|#....|#....|.###.|....#|....#|####.",
    "T": "#####|..#..|..#..|..#..|..#..|..#..|..#..",
    "U": "#...#|#...#|#...#|#...#|#...#|#...#|.###.",
    "V": "#...#|#...#|#...#|#...#|#...#|.#.#.|..#..",
    "W": "#...#|#...#|#...#|#.#.#|#.#.#|#.#.#|.#.#.",
    "X": "#...#|#...#|.#.#.|..#..|.#.#.|#...#|#...#",
    "Y": "#...#|#...#|.#.#.|..#..|..#..|..#..|..#..",
    "Z": "#####|....#|...#.|..#..|.#...|#....|#####",
    "0": ".###.|#...#|#..##|#.#.#|##..#|#...#|.###.",
    "1": "..#..|.##..|..#..|..#..|..#..|..#..|.###.",
    "2": ".###.|#...#|....#|...#.|..#..|.#...|#####",
    "3": "#####|...#.|..#..|...#.|....#|#...#|.###.",
    "4": "...#.|..##.|.#.#.|#..#.|#####|...#.|...#.",
    "5": "#####|#....|####.|....#|....#|#...#|.###.",
    "6": "..##.|.#...|#....|####.|#...#|#...#|.###.",
    "7": "#####|....#|...#.|..#..|.#...|.#...|.#...",
    "8": ".###.|#...#|#...#|.###.|#...#|#...#|.###.",
    "9": ".###.|#...#|#...#|.####|....#|...#.|.##..",
    " ": ".....|.....|.....|.....|.....|.....|.....",
    ".": ".....|.....|.....|.....|.....|.##..|.##..",
    "-": ".....|.....|.....|#####|.....|.....|.....",
    ":": ".....|.##..|.##..|.....|.##..|.##..|.....",
    "/": "....#|...#.|...#.|..#..|.#...|.#...|#....",
    "(": "...#.|..#..|.#...|.#...|.#...|..#..|...#.",
    ")": ".#...|..#..|...#.|...#.|...#.|..#..|.#...",
    "+": ".....|..#..|..#..|#####|..#..|..#..|.....",
    "_": ".....|.....|.....|.....|.....|.....|#####",
    "?": ".###.|#...#|....#|...#.|..#..|.....|..#..",
}
GLYPH_W, GLYPH_H = 5, 7


def glyph(char: str) -> list[str]:
    return FONT.get(char.upper(), FONT["?"]).split("|")


def text_width(text: str, scale: int) -> int:
    return max(0, len(text) * (GLYPH_W + 1) * scale - scale)


class Canvas:
    def __init__(self, width: int, height: int, color, alpha: bool = False) -> None:
        self.width, self.height, self.alpha = width, height, alpha
        self.channels = 4 if alpha else 3
        pixel = bytes(self._px(color))
        self.rows = [bytearray(pixel * width) for _ in range(height)]

    def _px(self, color) -> tuple:
        if self.alpha:
            return color if len(color) == 4 else (*color, 255)
        return color[:3]

    def rect(self, x: int, y: int, w: int, h: int, color) -> None:
        pixel = bytes(self._px(color))
        x0, x1 = max(0, x), min(self.width, x + w)
        if x1 <= x0:
            return
        for row in range(max(0, y), min(self.height, y + h)):
            self.rows[row][x0 * self.channels:x1 * self.channels] = pixel * (x1 - x0)

    def text(self, x: int, y: int, text: str, scale: int, color) -> None:
        for index, char in enumerate(text):
            gx = x + index * (GLYPH_W + 1) * scale
            for gy, line in enumerate(glyph(char)):
                for col, bit in enumerate(line):
                    if bit == "#":
                        self.rect(gx + col * scale, y + gy * scale, scale, scale, color)

    def png(self) -> bytes:
        color_type = 6 if self.alpha else 2
        raw = b"".join(b"\x00" + bytes(row) for row in self.rows)

        def chunk(kind: bytes, data: bytes) -> bytes:
            body = kind + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

        header = struct.pack(">IIBBBBB", self.width, self.height, 8, color_type, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.png())


def fit_scale(text: str, max_width: int, wanted: int) -> int:
    scale = wanted
    while scale > 1 and text_width(text, scale) > max_width:
        scale -= 1
    return scale


def splash(width: int, height: int, b: dict, title_y: int, scale: int) -> Canvas:
    bg, text, muted, accent = (hex_to_rgb(b[k]) for k in ("COLOR_BG", "COLOR_TEXT", "COLOR_MUTED", "COLOR_ACCENT"))
    canvas = Canvas(width, height, bg)
    name = b["OS_NAME"].upper()
    scale = fit_scale(name, int(width * 0.8), scale)
    x = (width - text_width(name, scale)) // 2
    canvas.text(x, title_y, name, scale, text)
    bar_y = title_y + GLYPH_H * scale + 3 * scale
    canvas.rect((width - 12 * scale) // 2, bar_y, 12 * scale, max(2, scale // 2), accent)
    sub = f"V{b['OS_VERSION']} {b['OS_CODENAME']}".upper()
    sub_scale = max(1, scale // 2)
    canvas.text((width - text_width(sub, sub_scale)) // 2, bar_y + 3 * scale, sub, sub_scale, muted)
    return canvas


def wallpaper(b: dict, width: int = 1920, height: int = 1080) -> Canvas:
    bg, surface, muted, accent = (hex_to_rgb(b[k]) for k in ("COLOR_BG", "COLOR_SURFACE", "COLOR_MUTED", "COLOR_ACCENT"))
    canvas = Canvas(width, height, bg)
    # faint dot grid
    for y in range(48, height, 48):
        for x in range(48, width, 48):
            canvas.rect(x, y, 2, 2, surface)
    name = b["OS_NAME"].upper()
    scale = fit_scale(name, width // 2, 8)
    # swaybg fills the screen and crops the sides on 16:10 and 4:3 screens
    # (VMs often start at 1024x768): keep the logo inside the 4:3 middle.
    safe_left = max(0, (width - height * 4 // 3) // 2)
    x, y = safe_left + 96, height - 96 - GLYPH_H * scale - 8 * 3
    canvas.rect(x, y - 4 * scale, 14 * scale, max(3, scale // 2), accent)
    canvas.text(x, y, name, scale, muted)
    sub = f"V{b['OS_VERSION']} {b['OS_CODENAME']}".upper()
    dim = tuple((m + s) // 2 for m, s in zip(muted, surface))
    canvas.text(x, y + GLYPH_H * scale + 2 * scale, sub, 3, dim)
    return canvas


def highlight(width: int, accent, alpha: int) -> Canvas:
    return Canvas(width, 36, (*accent, alpha), alpha=True)


def generate(b: dict, out: Path) -> list[Path]:
    accent = hex_to_rgb(b["COLOR_ACCENT"])
    files = {
        out / "bootloaders/grub-pc/splash.png": splash(1024, 768, b, title_y=110, scale=7),
        out / "bootloaders/grub-pc/theme/select_c.png": highlight(8, accent, 90),
        out / "bootloaders/grub-pc/theme/select_w.png": highlight(5, accent, 90),
        out / "bootloaders/grub-pc/theme/select_e.png": highlight(5, accent, 90),
        out / "includes.binary/isolinux/splash.png": splash(640, 480, b, title_y=34, scale=4),
        out / "includes.chroot/usr/local/share/wraith/wallpaper.png": wallpaper(b),
    }
    for path, canvas in files.items():
        canvas.save(path)
    return list(files)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        values = load(args.env)
    except (BrandingError, OSError) as err:
        print(f"make-art: {err}", file=sys.stderr)
        return 1
    for path in generate(values, args.out):
        print(f"make-art: wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
