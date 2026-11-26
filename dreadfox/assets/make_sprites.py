"""Build cut-out sprites and procedural animations from the raw pose stills.

  raw/<pose>.png  ->  sprites/<pose>.png          transparent, trimmed, normalized
                  ->  anim/<state>.webp           animated, transparent
                  ->  anim/<state>.gif            animated, dark background
Run: .venv/bin/python dreadfox/assets/make_sprites.py
"""
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter
from scipy import ndimage

HERE = Path(__file__).resolve().parent
RAW = HERE / "sprites" / "raw"
OUT = HERE / "sprites"
ANIM = HERE / "anim"
BG = (13, 10, 18)
BODY_H = 340
CANVAS = (440, 400)


# ---------------- cut-out ----------------

def cutout(path: Path, dark=10) -> Image.Image:
    im = Image.open(path).convert("RGBA")
    a = np.asarray(im).astype(np.int16)
    darkpx = a[..., :3].max(axis=2) < dark
    # background = dark pixels connected to the border (the outline stops the flood)
    lab, _ = ndimage.label(darkpx)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    bg = np.isin(lab, list(border))
    fg = ~bg
    # keep every substantial blob of the fox; drop specks and small fragments of
    # neighbouring sprites that touch the image edge
    fg = ndimage.binary_closing(fg, iterations=2)
    flab, n = ndimage.label(fg)
    if n > 1:
        sizes = ndimage.sum(fg, flab, range(1, n + 1))
        big = sizes.max()
        edge = set(np.unique(np.concatenate([flab[0], flab[-1], flab[:, 0], flab[:, -1]]))) - {0}
        keep = [i + 1 for i, s in enumerate(sizes)
                if s >= 0.015 * big and not ((i + 1) in edge and s < 0.15 * big)]
        # keep only pieces that touch (or nearly touch) the main body
        main = 1 + int(np.argmax(sizes))
        near = ndimage.binary_dilation(flab == main, iterations=4)
        keep = [k for k in keep if k == main or (near & (flab == k)).any()]
        fg = np.isin(flab, keep)
    fg = ndimage.binary_fill_holes(fg)
    alpha = ndimage.gaussian_filter(fg.astype(float), 0.6)   # soften the edge slightly
    out = np.asarray(im).copy()
    out[..., 3] = (np.clip(alpha, 0, 1) * 255).astype(np.uint8)
    img = Image.fromarray(out)
    return img.crop(img.getbbox())


def normalize(img: Image.Image, h=BODY_H) -> Image.Image:
    w = round(img.width * h / img.height)
    return img.resize((w, h), Image.LANCZOS)


# ---------------- frame helpers ----------------

def place(sprite, dx=0, dy=0, sx=1.0, sy=1.0, alpha=1.0, canvas=CANVAS):
    w, h = max(1, round(sprite.width * sx)), max(1, round(sprite.height * sy))
    s = sprite.resize((w, h), Image.LANCZOS) if (w, h) != sprite.size else sprite
    if alpha < 1:
        s = s.copy()
        s.putalpha(s.getchannel("A").point(lambda v: int(v * alpha)))
    frame = Image.new("RGBA", canvas, (0, 0, 0, 0))
    x = (canvas[0] - w) // 2 + int(dx)
    y = canvas[1] - h - 20 + int(dy)            # feet on a common ground line
    frame.alpha_composite(s, (x, y))
    return frame


def glow(size, center, radius, color, strength):
    g = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(g)
    cx, cy = center
    d.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(*color, int(255 * strength)))
    return g.filter(ImageFilter.GaussianBlur(radius / 2))


def add_light(frame, light):
    """Additive light, only where the frame (or the light itself) is visible."""
    rgb = ImageChops.add(frame.convert("RGB"), Image.composite(
        light.convert("RGB"), Image.new("RGB", frame.size), light.getchannel("A")))
    a = ImageChops.lighter(frame.getchannel("A"), light.getchannel("A").point(lambda v: v // 2))
    out = rgb.convert("RGBA")
    out.putalpha(a)
    return out


def shadow(frame, scale=1.0):
    sh = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(sh)
    cx, cy, rx = frame.width // 2, frame.height - 22, int(90 * scale)
    d.ellipse([cx - rx, cy - 8, cx + rx, cy + 8], fill=(0, 0, 0, 140))
    sh = sh.filter(ImageFilter.GaussianBlur(4))
    sh.alpha_composite(frame)
    return sh


def save(name, frames, ms):
    ANIM.mkdir(exist_ok=True)
    if isinstance(ms, int):
        ms = [ms] * len(frames)
    frames[0].save(ANIM / f"{name}.webp", save_all=True, append_images=frames[1:],
                   duration=ms, loop=0, lossless=True)
    flat = []
    for f in frames:
        b = Image.new("RGBA", f.size, (*BG, 255))
        b.alpha_composite(f)
        flat.append(b.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT))
    flat[0].save(ANIM / f"{name}.gif", save_all=True, append_images=flat[1:], duration=ms, loop=0,
                 disposal=2)


# ---------------- animations ----------------

def anim_idle(s, n=24):
    fr = []
    for i in range(n):
        t = 2 * math.pi * i / n
        fr.append(shadow(place(s, dy=-2.5 * math.sin(t), sy=1 + 0.012 * math.sin(t))))
    return fr


def anim_sway(s, n=32):
    fr = []
    for i in range(n):
        t = 2 * math.pi * i / n
        fr.append(shadow(place(s, dx=2 * math.sin(t), dy=-1.5 * math.sin(2 * t), sy=1 + 0.008 * math.sin(2 * t))))
    return fr


def anim_read(s, n=32):
    fr = []
    book = (CANVAS[0] // 2 + 8, CANVAS[1] - 20 - int(BODY_H * 0.62))
    for i in range(n):
        t = 2 * math.pi * i / n
        f = place(s, dy=-1.5 * math.sin(t))
        flick = 0.35 + 0.15 * math.sin(3 * t) + 0.08 * math.sin(7.3 * t)
        f = add_light(f, glow(CANVAS, book, 34, (255, 170, 60), flick))
        fr.append(shadow(f))
    return fr


def anim_rest_reading(s, n=40):
    """Resting: calm reading, slow breath and a soft, steady glow on the pages."""
    fr = []
    book = (CANVAS[0] // 2 + 8, CANVAS[1] - 20 - int(BODY_H * 0.62))
    for i in range(n):
        t = 2 * math.pi * i / n
        f = place(s, dy=-1.0 * math.sin(t), sy=1 + 0.006 * math.sin(t))
        f = add_light(f, glow(CANVAS, book, 30, (255, 175, 80), 0.22 + 0.04 * math.sin(t)))
        fr.append(shadow(f))
    return fr


def anim_strike(s):
    """wind-up, lunge, flash + slash, recover, rest."""
    keys = ([(-3 * k, 0, 0) for k in range(4)] +          # wind-up (lean back)
            [(10, 0, 0), (22, 0, 1)] +                     # lunge, flash
            [(24, 0, 2), (22, 0, 0)] +                     # slash trail
            [(22 - 4 * k, 0, 0) for k in range(6)] +       # recover
            [(0, 0, 0)] * 6)                               # rest
    fr = []
    for dx, dy, fx in keys:
        f = place(s, dx=dx, dy=dy)
        if fx == 1:
            white = Image.new("RGBA", CANVAS, (255, 245, 220, 0))
            white.putalpha(f.getchannel("A").point(lambda v: int(v * 0.3)))
            f.alpha_composite(white)
        if fx in (1, 2):
            arc = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
            d = ImageDraw.Draw(arc)
            cx, cy = CANVAS[0] // 2 + 120, CANVAS[1] - 20 - int(BODY_H * 0.55)
            d.arc([cx - 90, cy - 70, cx + 60, cy + 80], 250, 40,
                  fill=(255, 230, 170, 230 if fx == 1 else 120), width=6 if fx == 1 else 3)
            f.alpha_composite(arc.filter(ImageFilter.GaussianBlur(1.2)))
        fr.append(shadow(f))
    ms = [90] * 4 + [50, 60, 60, 70] + [60] * 6 + [120] * 6
    return fr, ms


def anim_walk_away(s, n=36):
    fr = []
    for i in range(n):
        p = i / (n - 1)
        step = abs(math.sin(math.pi * 4 * p))
        sc = 1 - 0.25 * p
        a = 1.0 if p < 0.6 else max(0.0, 1 - (p - 0.6) / 0.4)
        f = place(s, dx=40 * p, dy=-4 * step - 30 * p, sx=sc, sy=sc * (1 + 0.01 * step), alpha=a)
        fr.append(shadow(f, scale=sc) if a > 0.05 else f)
    fr += [Image.new("RGBA", CANVAS, (0, 0, 0, 0))] * 6
    return fr


def find_eye(img, test, region):
    a = np.asarray(img.convert("RGB")).astype(int)
    h, w = a.shape[:2]
    x0, x1, y0, y1 = int(region[0] * w), int(region[1] * w), int(region[2] * h), int(region[3] * h)
    sub = a[y0:y1, x0:x1]
    m = test(sub[..., 0], sub[..., 1], sub[..., 2])
    ys, xs = np.nonzero(m)
    if len(xs) < 5:
        return None
    return int(xs.mean()) + x0, int(ys.mean()) + y0


def anim_portrait(raw, state, n=30):
    """Eye-glow pulse. healthy: amber eye glows; wounded: red scar eye flares; critical: dim."""
    p = raw.convert("RGBA")
    red = find_eye(p, lambda r, g, b: (r > 170) & (g < 70) & (b < 70), (0.62, 0.85, 0.33, 0.50))
    amb = find_eye(p, lambda r, g, b: (r > 200) & (g > 150) & (b < 90), (0.42, 0.65, 0.33, 0.50))
    fr = []
    for i in range(n):
        t = 2 * math.pi * i / n
        pulse = 0.5 + 0.5 * math.sin(t)
        f = p.copy()
        if state == "healthy" and amb:
            f = add_light(f, glow(f.size, amb, 26, (255, 180, 40), 0.35 + 0.35 * pulse))
        elif state == "wounded" and red:
            f = add_light(f, glow(f.size, red, 34, (255, 30, 20), 0.45 + 0.45 * pulse))
        elif state == "critical":
            f = ImageEnhance.Brightness(ImageEnhance.Color(f).enhance(0.4)).enhance(0.55 + 0.1 * pulse)
        fr.append(f)
    return fr, (red, amb)


STATES = {   # agent state -> (pose, animation)
    "idle": ("read_ledger", anim_rest_reading),  # resting: reading the ledger
    "ready": ("idle", anim_idle),               # fists-ready stance (spare)
    "review": ("hold_ledger", anim_sway),       # reviewing positions & memory
    "research": ("read_ledger", anim_read),     # reading news, recalling raids
    "ponder": ("ponder", anim_sway),            # Attacker vs Warden debate
    "raid": ("strike", None),                   # order placed
    "done": ("walk_away", anim_walk_away),      # run finished
}


def main():
    sprites = {}
    for f in sorted(RAW.glob("*.png")):
        if f.stem == "portrait":
            continue
        s = normalize(cutout(f))
        s.save(OUT / f"{f.stem}.png")
        sprites[f.stem] = s
        print(f"sprite {f.stem}: {s.size}")
    for state, (pose, fn) in STATES.items():
        if state == "raid":
            fr, ms = anim_strike(sprites[pose])
        else:
            fr, ms = fn(sprites[pose]), (110 if state == "idle" else 90 if state != "done" else 80)
        save(state, fr, ms)
        print(f"anim {state}: {len(fr)} frames")
    raw = Image.open(RAW / "portrait.png")
    for st in ("healthy", "wounded", "critical"):
        fr, eyes = anim_portrait(raw, st)
        fr = [f.resize((310, 450), Image.LANCZOS) for f in fr]
        save(f"portrait_{st}", fr, 70)
    print("eyes found (red, amber):", eyes)


if __name__ == "__main__":
    main()
