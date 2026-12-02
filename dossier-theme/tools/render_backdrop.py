#!/usr/bin/env python3
"""Renders Dossier's backdrop stills (images/photon.png, images/grid.png).

Pre-rendered on purpose: the Dossier motion budget says nothing runs in Game Mode, so the photon
field is one PNG the theme shows as a background (decoded once, painted once).

  python3 tools/render_backdrop.py --serif InstrumentSerif-Regular.(ttf|woff) --mono JetBrainsMono-Regular.(ttf|woff)

Fonts: any TTF/OTF/WOFF of Instrument Serif and JetBrains Mono (both SIL OFL; e.g. the
@fontsource packages' .woff files). Needs Pillow + numpy.

What's in it (all original, generated here):
  - ink ground with a faint Nightgrid rule grid (128 px) and + crosshairs at the four corners
  - an outlined ghost word, "NIGHTGRID", at under 5 % opacity
  - the photon field: a dot-matrix sphere struck by a beam that splits into rays; one ray is Signal red
  - a leader line (elbow, then straight, ring node at the end) to an indexed mono caption, and a
    Code 128 barcode of the theme's own id, NG-D-DOSSIER (real data, as the language asks)
"""
import argparse, math, os
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
THEME = os.path.join(HERE, "..", "Dossier")
W, H, S = 1920, 1080, 2               # output size, supersampling factor

INK0 = (5, 5, 6)
GRID = (17, 17, 20)
RULE = (58, 58, 64)
PAPER3 = (94, 92, 88)
PAPER2 = (154, 152, 147)
PAPER = (236, 234, 229)
SIGNAL = (227, 38, 60)

CODES = (
    "11011001100", "11001101100", "11001100110", "10010011000", "10010001100", "10001001100",
    "10011001000", "10011000100", "10001100100", "11001001000", "11001000100", "11000100100",
    "10110011100", "10011011100", "10011001110", "10111001100", "10011101100", "10011100110",
    "11001110010", "11001011100", "11001001110", "11011100100", "11001110100", "11101101110",
    "11101001100", "11100101100", "11100100110", "11101100100", "11100110100", "11100110010",
    "11011011000", "11011000110", "11000110110", "10100011000", "10001011000", "10001000110",
    "10110001000", "10001101000", "10001100010", "11010001000", "11000101000", "11000100010",
    "10110111000", "10110001110", "10001101110", "10111011000", "10111000110", "10001110110",
    "11101110110", "11010001110", "11000101110", "11011101000", "11011100010", "11011101110",
    "11101011000", "11101000110", "11100010110", "11101101000", "11101100010", "11100011010",
    "11101111010", "11001000010", "11110001010", "10100110000", "10100001100", "10010110000",
    "10010000110", "10000101100", "10000100110", "10110010000", "10110000100", "10011010000",
    "10011000010", "10000110100", "10000110010", "11000010010", "11001010000", "11110111010",
    "11000010100", "10001111010", "10100111100", "10010111100", "10010011110", "10111100100",
    "10011110100", "10011110010", "11110100100", "11110010100", "11110010010", "11011011110",
    "11011110110", "11110110110", "10101111000", "10100011110", "10001011110", "10111101000",
    "10111100010", "11110101000", "11110100010", "10111011110", "10111101110", "11101011110",
    "11110101110", "11010000100", "11010010000", "11010011100",
)
STOP = "1100011101011"


def code128b(text):
    """Module string (1 = bar) for Code 128 set B, with checksum, start and stop."""
    vals = [ord(c) - 32 for c in text]
    if any(v < 0 or v > 94 for v in vals):
        raise ValueError("Code 128B covers printable ASCII only")
    check = (104 + sum((i + 1) * v for i, v in enumerate(vals))) % 103
    return CODES[104] + "".join(CODES[v] for v in vals) + CODES[check] + STOP


def mix(c, a, base=INK0):
    return tuple(round(base[i] + (c[i] - base[i]) * a) for i in range(3))


def plus(d, x, y, arm, col, w=1):
    d.line([(x - arm, y), (x + arm, y)], fill=col, width=w)
    d.line([(x, y - arm), (x, y + arm)], fill=col, width=w)


def ground(img, d):
    step = 128 * S
    for x in range(0, img.width, step):
        d.line([(x, 0), (x, img.height)], fill=GRID, width=S)
    for y in range(0, img.height, step):
        d.line([(0, y), (img.width, y)], fill=GRID, width=S)
    m, arm = 48 * S, 9 * S
    for x, y in [(m, m), (img.width - m, m), (m, img.height - m), (img.width - m, img.height - m)]:
        plus(d, x, y, arm, RULE, S)


def ghost_word(img, serif, word="NIGHTGRID"):
    size = 300 * S
    font = ImageFont.truetype(serif, size)
    mask = Image.new("L", img.size, 0)
    md = ImageDraw.Draw(mask)
    x, y = 72 * S, 150 * S
    md.text((x, y), word, font=font, fill=255, stroke_width=S, stroke_fill=255)
    md.text((x, y), word, font=font, fill=0)            # hollow it out: outline only
    tint = Image.new("RGB", img.size, PAPER)
    img.paste(Image.blend(img, tint, 0.045), (0, 0), mask)   # 4.5 % paper


def photon(img, d, cx, cy, r):
    """Dot-matrix sphere, lit from the upper left where the beam lands."""
    pitch = 9 * S
    light = np.array([-0.55, -0.6, 0.58]); light /= np.linalg.norm(light)
    for gy in range(int(cy - r), int(cy + r) + 1, pitch):
        for gx in range(int(cx - r), int(cx + r) + 1, pitch):
            dx, dy = (gx - cx) / r, (gy - cy) / r
            q = dx * dx + dy * dy
            if q > 1:
                continue
            n = np.array([dx, dy, math.sqrt(1 - q)])
            lam = max(0.0, float(n @ light))
            v = 0.08 + 0.92 * lam ** 1.6
            rad = (0.6 + 3.4 * v) * S
            col = mix(PAPER, 0.08 + 0.32 * v)
            d.ellipse([gx - rad, gy - rad, gx + rad, gy + rad], fill=col)
    # beam in from the upper left, striking the lit side
    hit = (cx - 0.62 * r, cy - 0.62 * r)
    d.line([(cx - 4.6 * r, cy - 2.75 * r), hit], fill=mix(PAPER, 0.42), width=S)
    # rays out of the far side, fanning down and right; one is Signal red
    exit_ = (cx + 0.7 * r, cy + 0.7 * r)
    for k, ang in enumerate([18, 26, 33, 40, 47, 55]):
        a = math.radians(ang)
        end = (exit_[0] + math.cos(a) * 1.55 * r, exit_[1] + math.sin(a) * 1.55 * r)
        red = k == 2
        d.line([exit_, end], fill=mix(SIGNAL, 0.85) if red else mix(PAPER, 0.16 + 0.03 * k), width=S + (S if red else 0))
    return hit


def caption(img, d, mono, cx, cy, r):
    """Leader line from the sphere to an indexed caption, and a barcode of real data."""
    f = ImageFont.truetype(mono, 13 * S)
    start = (cx - 0.70 * r, cy + 0.72 * r)
    elbow = (start[0] - 46 * S, start[1] + 46 * S)
    end = (elbow[0] - 210 * S, elbow[1])
    d.line([start, elbow, end], fill=RULE, width=S)
    d.ellipse([start[0] - 4 * S, start[1] - 4 * S, start[0] + 4 * S, start[1] + 4 * S], outline=PAPER3, width=S)
    d.text((end[0], end[1] - 22 * S), "05   PHOTON FIELD", font=f, fill=PAPER3)
    d.text((end[0], end[1] + 8 * S), "NG-D \u00b7 DOSSIER \u00b7 DRAFT 1", font=f, fill=mix(PAPER3, 0.7))
    data = "NG-D-DOSSIER"
    mods = code128b(data)
    mw, bh = 1 * S, 22 * S
    bx, by = end[0], end[1] + 34 * S
    for i, m in enumerate(mods):
        if m == "1":
            d.rectangle([bx + i * mw, by, bx + (i + 1) * mw - 1, by + bh], fill=mix(PAPER2, 0.42))


def finish(img, path):
    img = img.resize((W, H), Image.LANCZOS)
    # Fixed palette: every pixel is a mix of ink with paper, rule or Signal, so 256 ramps along
    # those three lines are visually lossless and keep the PNG ~4x smaller (and the red exact).
    pal = []
    for c, n in ((PAPER, 160), (RULE, 48), (SIGNAL, 48)):
        pal += [v for k in range(n) for v in mix(c, k / (n - 1))]
    p = Image.new("P", (1, 1))
    p.putpalette(pal)
    img = img.quantize(palette=p, dither=Image.Dither.NONE)
    img.save(path, optimize=True)
    print(path, os.path.getsize(path), "bytes")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serif", required=True)
    ap.add_argument("--mono", required=True)
    a = ap.parse_args()
    out = os.path.join(THEME, "images")
    os.makedirs(out, exist_ok=True)

    g = Image.new("RGB", (W * S, H * S), INK0)
    ground(g, ImageDraw.Draw(g))
    finish(g.copy(), os.path.join(out, "grid.png"))

    ghost_word(g, a.serif)
    d = ImageDraw.Draw(g)
    cx, cy, r = 1488 * S, 560 * S, 250 * S
    photon(g, d, cx, cy, r)
    caption(g, d, a.mono, cx, cy, r)
    finish(g, os.path.join(out, "photon.png"))


if __name__ == "__main__":
    main()
