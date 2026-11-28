"""The Warden: a stern old owl in spectacles (pixel art drawn in code, same dark palette as the Fox).

  .venv/bin/python dreadfox/assets/make_warden.py
  -> sprites/warden.png                     still (transparent)
  -> anim/warden_idle.webp|gif              breathing + slow blink
  -> anim/warden_veto.webp|gif              brows drop, wing lifts the crimson VETO seal
  -> anim/warden_nod.webp|gif               approving nod
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

HERE = Path(__file__).resolve().parent
OUT, ANIM = HERE / "sprites", HERE / "anim"
BG = (13, 10, 18)
W, H, SCALE = 64, 84, 5

C = {
    "outline": (18, 12, 20), "dark": (52, 44, 56), "mid": (86, 74, 84), "light": (128, 112, 112),
    "belly": (172, 156, 136), "bar": (116, 100, 98), "disc": (190, 178, 156), "disc_d": (150, 136, 120),
    "eye": (232, 164, 44), "eye_d": (176, 110, 26), "pupil": (14, 10, 14), "glint": (255, 244, 210),
    "gold": (217, 164, 65), "gold_d": (150, 106, 36), "beak": (204, 152, 62), "beak_d": (140, 98, 40),
    "talon": (182, 142, 64), "book": (112, 22, 30), "book_d": (74, 14, 20), "page": (214, 200, 168),
    "seal": (176, 26, 34), "seal_d": (110, 14, 20), "lid": (96, 82, 90),
}


def ell(d, cx, cy, rx, ry, fill):
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=C[fill])


def draw(bob=0, blink=False, brow=0, wing=0.0, seal=0.0, nod=0):
    """One frame at 64x84. bob: body breath (px); blink; brow: extra frown (px);
    wing: 0..1 right wing raised; seal: 0..1 VETO seal size; nod: head dip (px)."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # rule-book perch
    d.rectangle([10, 73, 54, 82], fill=C["book"])
    d.rectangle([10, 73, 54, 75], fill=C["page"])
    d.rectangle([10, 80, 54, 82], fill=C["book_d"])
    d.line([12, 77, 52, 77], fill=C["gold"])
    by = bob
    # body + wings
    ell(d, 32, 53 + by, 18, 21, "dark")
    ell(d, 32, 55 + by, 15, 18, "mid")
    ell(d, 32, 57 + by, 10, 15, "belly")
    for row in range(5):                                      # chevron barring on the belly
        y = 48 + by + row * 5
        for x in range(25, 40, 4):
            d.line([x, y, x + 1, y + 1, x + 2, y], fill=C["bar"])
    ell(d, 15, 54 + by, 6, 15, "dark")                        # left wing
    d.line([12, 46 + by, 12, 64 + by], fill=C["mid"])
    if wing <= 0:
        ell(d, 49, 54 + by, 6, 15, "dark")                    # right wing at rest
        d.line([52, 46 + by, 52, 64 + by], fill=C["mid"])
    else:                                                     # right wing raised toward the seal
        lift = int(14 * wing)
        d.polygon([(43, 46 + by), (50, 40 + by - lift), (57, 38 + by - lift), (62, 42 + by - lift),
                   (60, 52 + by - lift // 2), (54, 62 + by), (46, 64 + by)], fill=C["dark"])
        for k in range(3):                                    # primary feathers
            d.line([47 + k * 3, 60 + by - k, 53 + k * 2, 44 + by - lift + k * 2], fill=C["mid"])
    # keys on a ring at the hip
    d.ellipse([38, 62 + by, 44, 68 + by], outline=C["gold"])
    for kx, ky in ((40, 69), (43, 68)):
        d.line([kx, ky + by, kx, ky + 4 + by], fill=C["gold"])
        d.point([(kx + 1, ky + 3 + by), (kx + 1, ky + 4 + by)], fill=C["gold_d"])
    # talons on the book
    for fx in (26, 36):
        for t in (-2, 0, 2):
            d.line([fx + t, 70, fx + t, 73], fill=C["talon"])
    # head
    hy = 25 + by + nod
    ell(d, 32, hy, 17, 14, "dark")
    ell(d, 32, hy + 1, 15, 12, "mid")
    for sx in (-1, 1):                                        # ear tufts (stern, angled in)
        x0 = 32 + sx * 15
        d.polygon([(x0, hy - 6), (x0 + sx * 3, hy - 17), (x0 - sx * 6, hy - 9)], fill=C["dark"])
        d.line([x0 + sx * 2, hy - 14, x0 - sx * 2, hy - 8], fill=C["mid"])
    for ex in (25, 39):                                       # facial discs
        ell(d, ex, hy + 1, 7, 7, "disc")
        d.arc([ex - 7, hy - 6, ex + 7, hy + 8], 20, 160, fill=C["disc_d"])
    for ex in (25, 39):                                       # eyes
        if blink:
            d.line([ex - 3, hy + 1, ex + 3, hy + 1], fill=C["lid"])
            d.line([ex - 3, hy + 2, ex + 3, hy + 2], fill=C["outline"])
        else:
            ell(d, ex, hy + 1, 4, 4, "eye")
            d.arc([ex - 4, hy - 3, ex + 4, hy + 5], 200, 340, fill=C["eye_d"])
            ell(d, ex, hy + 1, 2, 2, "pupil")
            d.point([(ex - 1, hy)], fill=C["glint"])
    for sx in (-1, 1):                                        # furrowed brows, deeper when vetoing
        x_out, x_in = 32 + sx * 13, 32 + sx * 3
        d.line([x_out, hy - 7, x_in, hy - 4 + brow], fill=C["outline"], width=2)
    for ex in (25, 39):                                       # gold spectacles
        d.ellipse([ex - 5, hy - 4, ex + 5, hy + 6], outline=C["gold"])
        d.point([(ex + 2, hy - 2)], fill=C["glint"])
    d.line([30, hy, 34, hy], fill=C["gold"])
    d.line([20, hy, 15, hy - 2], fill=C["gold_d"])
    d.line([44, hy, 49, hy - 2], fill=C["gold_d"])
    d.polygon([(30, hy + 5), (34, hy + 5), (32, hy + 10)], fill=C["beak"])   # beak
    d.line([32, hy + 6, 32, hy + 9], fill=C["beak_d"])
    if seal > 0:                                              # crimson VETO seal held up
        r = max(2, int(7 * seal))
        cx, cy = 56, 36 + by - int(10 * wing)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=C["seal"], outline=C["seal_d"])
        if r >= 5:
            d.line([cx - 3, cy - 3, cx + 3, cy + 3], fill=C["page"], width=2)
            d.line([cx - 3, cy + 3, cx + 3, cy - 3], fill=C["page"], width=2)
    return outline(im)


def outline(im):
    """1-px dark outline around the silhouette, like the Fox sprites."""
    a = np.asarray(im)
    mask = a[..., 3] > 0
    ring = ndimage.binary_dilation(mask) & ~mask
    out = a.copy()
    out[ring] = (*C["outline"], 255)
    return Image.fromarray(out)


def up(im):
    return im.resize((W * SCALE, H * SCALE), Image.NEAREST)


def save_anim(name, frames, ms):
    big = [up(f) for f in frames]
    big[0].save(ANIM / f"{name}.webp", save_all=True, append_images=big[1:], duration=ms, loop=0,
                lossless=True, disposal=2)
    dark = []
    for f in big:
        bg = Image.new("RGBA", f.size, (*BG, 255))
        bg.alpha_composite(f)
        dark.append(bg.convert("RGB"))
    dark[0].save(ANIM / f"{name}.gif", save_all=True, append_images=dark[1:], duration=ms, loop=0)


def main():
    OUT.mkdir(exist_ok=True)
    ANIM.mkdir(exist_ok=True)
    up(draw()).save(OUT / "warden.png")
    idle = [draw(bob=1 if (i // 6) % 2 else 0, blink=i in (17, 18)) for i in range(24)]
    save_anim("warden_idle", idle, 110)
    veto = [draw(brow=min(2, i // 2), wing=min(1.0, i / 6), seal=min(1.0, max(0.0, (i - 3) / 5)))
            for i in range(12)] + [draw(brow=2, wing=1.0, seal=1.0)] * 8
    save_anim("warden_veto", veto, 90)
    nod = [draw(nod=n) for n in (0, 1, 2, 3, 3, 2, 1, 0, 0, 1, 2, 1, 0, 0)]
    save_anim("warden_nod", nod, 90)
    print("warden sprites written")


if __name__ == "__main__":
    main()
