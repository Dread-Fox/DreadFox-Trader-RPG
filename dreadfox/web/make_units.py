"""Placeholder pixel-art units for the battlefield (bull & bear soldiers, banners).

Run: .venv/bin/python -m dreadfox.web.make_units
Writes dreadfox/web/static/sprites/{bull,bear}_{0,1}.png and banners. Replace with real art anytime
(same file names, any size; the game scales them).
"""
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent / "static" / "sprites"
SCALE = 4

# 16 x 12 maps, facing RIGHT. Legend below; '.' = transparent.
BULL = [
    "................",
    "...........H..H.",
    "..........HBBBH.",
    "....AAAAAABBBEBB",
    "..AABBBBBBBBBBBN",
    ".TABBBBBBBBBBBBN",
    ".T.BBBBBBBBBBB..",
    "...BGGGGGGGGB...",
    "...BB..BB..BB...",
    "...L1..L2..L1...",
    "...L1..L2..L1...",
    "...KK..KK..KK...",
]
BEAR = [
    "................",
    "..........ee....",
    ".........eBBe...",
    "....RRRRRBBBBB..",
    "..RRBBBBBBBBBBEN",
    "..RBBBBBBBBBBBBN",
    "...BBBBBBBBBBBB.",
    "...BSSSSSSSSB...",
    "...BB..BB..BB...",
    "...L1..L2..L1...",
    "...L1..L2..L1...",
    "...CC..CC..CC...",
]
PAL_BULL = {"B": (139, 90, 43), "H": (236, 224, 196), "A": (217, 164, 65), "E": (20, 14, 10),
            "N": (95, 58, 30), "T": (95, 58, 30), "G": (217, 164, 65), "L": (110, 70, 34), "K": (40, 28, 20)}
PAL_BEAR = {"B": (70, 44, 36), "e": (40, 26, 22), "R": (192, 48, 42), "E": (240, 220, 200),
            "N": (20, 14, 10), "S": (192, 48, 42), "L": (55, 34, 28), "C": (25, 16, 14)}


def render(grid, pal, frame):
    img = Image.new("RGBA", (16, 12), (0, 0, 0, 0))
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            if ch == ".":
                continue
            if ch in "12":                                   # legs alternate between frames
                show = (ch == "1") == (frame == 0)
                if not show:
                    continue
                ch = "L"
            img.putpixel((x, y), pal[ch] + (255,))
    return img.resize((16 * SCALE, 12 * SCALE), Image.NEAREST)


def banner(color, emblem):
    img = Image.new("RGBA", (10, 16), (0, 0, 0, 0))
    for y in range(16):
        img.putpixel((1, y), (120, 100, 80, 255))           # pole
    for y in range(1, 8):
        for x in range(2, 10 - (y % 2)):
            img.putpixel((x, y), color + (255,))
    for (x, y) in emblem:
        img.putpixel((x, y), (236, 224, 196, 255))
    return img.resize((10 * SCALE, 16 * SCALE), Image.NEAREST)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for f in (0, 1):
        render(BULL, PAL_BULL, f).save(OUT / f"bull_{f}.png")
        render(BEAR, PAL_BEAR, f).transpose(Image.FLIP_LEFT_RIGHT).save(OUT / f"bear_{f}.png")  # bears face left
    banner((63, 163, 77), [(4, 3), (5, 2), (6, 3), (5, 4)]).save(OUT / "banner_bull.png")
    banner((192, 48, 42), [(4, 4), (5, 3), (6, 4), (5, 5)]).save(OUT / "banner_bear.png")
    print("units written to", OUT)


if __name__ == "__main__":
    main()
