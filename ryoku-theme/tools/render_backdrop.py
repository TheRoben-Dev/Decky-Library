#!/usr/bin/env python3
"""Renders Ryoku's backdrop stills: images/ink-sun.png, images/blue-hour.png, images/red-field.png.

All original artwork, generated here from noise (no third-party image is used or traced). The
style follows Ryoku Linux's wallpapers: sumi-e ink-wash ridges fading into mist, a red sun,
a few birds, and the whole thing dithered (Ryoku's own artwork is dithered).

  python3 tools/render_backdrop.py           # needs numpy + Pillow

Pre-rendered on purpose: nothing runs in Game Mode. Each still is drawn at 960x540, ordered-dithered
(4x4 Bayer) to a small palette and scaled 2x with nearest neighbour, so it stays crisp on the
Ally's 1080p panel and compresses to a small indexed PNG.
"""
import os
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "Ryoku", "images")
W, H = 960, 540
BAYER = (np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) + 0.5) / 16 - 0.5

SCENES = {
    # sky top, sky horizon, sun, ridge far → near, mist colour, accent birds, seed
    "ink-sun": dict(sky0=(0, 0, 0), sky1=(22, 20, 19), sun=(226, 52, 42), sun_xy=(0.70, 0.29), sun_r=0.17,
                    ridges=[(30, 28, 26), (21, 20, 19), (13, 12, 12), (3, 3, 3)], mist=(52, 48, 44),
                    birds=(70, 64, 58), seed=7, spatter=True),
    "blue-hour": dict(sky0=(6, 18, 30), sky1=(30, 58, 82), sun=(222, 22, 92), sun_xy=(0.66, 0.31), sun_r=0.15,
                      ridges=[(22, 38, 56), (15, 27, 42), (9, 16, 26), (3, 5, 9)], mist=(48, 78, 104),
                      birds=(6, 12, 20), seed=21, spatter=False, cloud=(150, 78, 60)),
    "red-field": dict(sky0=(66, 6, 10), sky1=(112, 12, 18), sun=(20, 6, 8), sun_xy=(0.72, 0.29), sun_r=0.16,
                      ridges=[(70, 8, 12), (48, 6, 9), (28, 4, 6), (8, 2, 3)], mist=(130, 18, 22),
                      birds=(16, 3, 4), seed=33, spatter=False),
}


def fbm1d(rng, n, octaves=7, base=3):
    """Fractal 1-D noise in [0,1] (sum of interpolated random octaves)."""
    out = np.zeros(n)
    amp, total = 1.0, 0.0
    for o in range(octaves):
        k = base * 2 ** o + 1
        pts = rng.random(k)
        out += amp * np.interp(np.linspace(0, k - 1, n), np.arange(k), pts)
        total += amp
        amp *= 0.52
    return out / total


def fbm2d(rng, h, w, octaves=5, base=4):
    out = np.zeros((h, w))
    amp, total = 1.0, 0.0
    for o in range(octaves):
        gh, gw = base * 2 ** o + 1, int(base * 2 ** o * w / h) + 1
        g = rng.random((gh, gw))
        g = np.array(Image.fromarray((g * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC), float) / 255
        out += amp * g
        total += amp
        amp *= 0.5
    return out / total


def render(name, sc):
    rng = np.random.default_rng(sc["seed"])
    y = np.linspace(0, 1, H)[:, None]
    x = np.linspace(0, 1, W)[None, :]
    sky0, sky1 = np.array(sc["sky0"], float), np.array(sc["sky1"], float)
    t = np.clip(y / 0.78, 0, 1) ** 1.6
    img = sky0 * (1 - t[..., None]) + sky1 * t[..., None]
    img = np.broadcast_to(img, (H, W, 3)).copy()

    # wash grain: big soft blotches, like ink bleeding into paper
    grain = fbm2d(rng, H, W, 5, 3) - 0.5
    img += grain[..., None] * 14

    # clouds (blue hour): a few long dim bands lit from below
    if "cloud" in sc:
        cn = fbm2d(rng, H, W, 5, 2)
        band = np.exp(-((y - 0.58) / 0.07) ** 2) + 0.7 * np.exp(-((y - 0.66) / 0.05) ** 2)
        a = np.clip((cn - 0.5) * 3.2, 0, 1) * band * 0.55
        img = img * (1 - a[..., None]) + np.array(sc["cloud"], float) * a[..., None]

    # sun: a disc with a ragged, spattered edge
    cx, cy = sc["sun_xy"]
    r = sc["sun_r"]
    d = np.sqrt(((x - cx) * W / H) ** 2 + (y - cy) ** 2) / r
    edge = fbm2d(rng, H, W, 5, 6)
    disc = np.clip((1.0 - d + (edge - 0.5) * 0.10) * 40, 0, 1)
    sun = np.array(sc["sun"], float)
    if sc.get("spatter"):
        # flecks of paper inside the disc, denser at the rim
        fleck = (rng.random((H, W)) < (0.0015 + 0.05 * np.clip(d - 0.7, 0, 1) ** 2)) & (d < 1)
        disc = np.where(fleck, disc * 0.15, disc)
        # spray beyond the rim
        spray = (rng.random((H, W)) < 0.03 * np.exp(-((d - 1.05) / 0.06) ** 2)) & (d > 1)
        disc = np.maximum(disc, spray * 0.9)
    img = img * (1 - disc[..., None]) + sun * disc[..., None]

    # ridges: far to near, each dark at the crest and fading into mist below (ink wash)
    mist = np.array(sc["mist"], float)
    n = len(sc["ridges"])
    for i, col in enumerate(sc["ridges"]):
        base = 0.52 + i * 0.11
        amp = 0.20 - i * 0.025
        nz = fbm1d(rng, W, 8, 2 + i)
        peaks = 1 - np.abs(2 * fbm1d(rng, W, 6, 1 + i) - 1)          # ridged: sharp summits
        ridge = base - amp * (0.55 * peaks ** 2.2 + 0.45 * nz) * 1.5
        if i == n - 1:
            ridge = 0.93 - 0.06 * fbm1d(rng, W, 8, 6)
            near_ridge = ridge
        below = y - ridge[None, :]
        inside = below > 0
        # wash: full ink near the crest, thinning into mist further down (except the nearest band)
        depth = 0.05 + 0.025 * i
        wash = np.exp(-np.clip(below, 0, None) / depth) if i < n - 1 else np.ones_like(below)
        wash = np.clip(wash + (fbm2d(rng, H, W, 4, 5) - 0.5) * 0.3, 0, 1)
        c = np.array(col, float)
        fog = mist * (0.75 - 0.15 * i)                                  # nearer mist is darker
        layer = c * wash[..., None] + fog * (1 - wash[..., None])
        img = np.where(inside[..., None], layer, img)
        # soft dry-brush lip along the crest
        lip = np.exp(-((below) / 0.004) ** 2) * 0.5
        img = img * (1 - lip[..., None]) + (c * 0.7) * lip[..., None]

    # grass: thin dark blades along the bottom edge
    pil = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    dr = ImageDraw.Draw(pil)
    near = sc["ridges"][-1]
    for _ in range(420):
        gx = rng.uniform(0, W - 1)
        gy = near_ridge[int(gx)] * H + 2
        gh = rng.uniform(6, 34) * (1.0 if gx < W * 0.35 or gx > W * 0.8 else 0.5)
        lean = rng.uniform(-8, 8)
        dr.line([(gx, gy), (gx + lean, gy - gh)], fill=tuple(int(v) for v in near), width=1)
    # birds: a loose flock of small ink ticks
    bx, by = W * rng.uniform(0.18, 0.32), H * 0.18
    for _ in range(9):
        px, py = bx + rng.uniform(-90, 120), by + rng.uniform(-40, 50)
        s = rng.uniform(3, 6)
        dr.line([(px - s, py - s * 0.45), (px, py), (px + s, py - s * 0.55)], fill=sc["birds"], width=1)
    img = np.array(pil, float)

    # ordered dither to a 32-colour palette, then 2x nearest
    noisy = img + np.tile(BAYER, (H // 4 + 1, W // 4 + 1))[:H, :W, None] * 18
    q = Image.fromarray(np.clip(noisy, 0, 255).astype(np.uint8)).quantize(32, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    q = q.resize((W * 2, H * 2), Image.NEAREST)
    path = os.path.join(OUT, name + ".png")
    q.save(path, optimize=True)
    print(path, os.path.getsize(path), "bytes")


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for k, v in SCENES.items():
        render(k, v)
