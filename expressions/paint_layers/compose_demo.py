# -*- coding: utf-8 -*-
"""
compose_demo.py — 8種の素材だけを重ねて、参照画像のような絵になるかを確かめる
  python compose_demo.py   → composite.png
重ね方は「通常」のアルファ合成のみ。LAYERS の上から順に下→上へ重なる。
"""
import os
import cv2
import numpy as np
from simulate import load, render, HERE

W, H = 1600, 1980
IVORY, WHITE, PALE = ("e6e5e1", "f7f6f2"), ("eeedea", "fbfaf7"), ("ccd4d9", "e3e7e8")
NAVY, BLUE, SLATE = ("10131d", "232d40"), ("2b415c", "46617f"), ("71818f", "8d9ba7")
MIST, SKY, BEIGE, INK, CHAR = ("97a4af", "b4bec5"), ("5f7f98", "9fb3c1"), ("b8ae9e", "d6cfc3"), ("0d1019", "272d3a"), ("3a3f48", "6d7278")

# (素材, 色, 左, 上, 幅, 高さ, 拡大率, スライダー, 不透明度)
LAYERS = [
    ("glaze", BEIGE, 0, 370, 370, 380, 1, dict(dry=.5), .9),
    ("glaze", SKY, 1120, -60, 560, 560, 1, dict(dry=.55, seed=3), 1),
    ("drybrush", SKY, 1330, -80, 330, 520, 1, dict(dry=.62, seed=4), .9),
    ("glaze", BEIGE, 1130, 210, 260, 260, 1, dict(seed=8, dry=.6), .8),
    ("slab", IVORY, 640, -60, 370, 820, 1, dict(dir=0, dry=.35, seed=2, thick=.6), 1),
    ("slab", PALE, 990, 150, 170, 880, 1, dict(dir=0, dry=.4, seed=5, thick=.6), .9),
    ("slab", WHITE, -40, 730, 440, 130, 1, dict(dry=.15, seed=6, thick=.6), 1),
    ("drybrush", SLATE, 130, 60, 230, 300, 1, dict(dry=.7, seed=9), .45),
    # 左の灰青
    ("slab", MIST, -60, 860, 360, 820, 1, dict(dir=0, dry=.55, seed=11, thick=.6), 1),
    ("glaze", SLATE, 90, 890, 200, 620, 1, dict(dry=.6, seed=12), .8),
    ("drybrush", PALE, -60, 1380, 420, 330, 1, dict(dry=.8, seed=13), .9),
    # 右の灰青
    ("slab", SLATE, 1150, 450, 500, 385, 1, dict(dir=0, dry=.35, seed=14), 1),
    ("drybrush", CHAR, 1390, 470, 240, 370, 1, dict(dry=.8, seed=15), .75),
    ("scrape", PALE, 1370, 500, 60, 330, 1, dict(dry=.75, seed=16), .8),
    # 中央の擦れた黒
    ("scrape", INK, 620, 1060, 330, 420, 1, dict(dry=.80, seed=17), 1),
    ("scrape", CHAR, 640, 690, 270, 130, 1, dict(dry=.85, seed=18), .8),
    ("slab", INK, 830, 1240, 800, 165, 1, dict(dry=.6, seed=19, thick=.6), 1),
    ("drybrush", BEIGE, 1430, 1220, 190, 300, 1, dict(dry=.7, seed=20), .85),
    ("scrape", PALE, 930, 1250, 420, 150, 1, dict(dry=.88, seed=21, dir=1), .75),
    # 下段
    ("slab", MIST, 1090, 1430, 330, 600, 1, dict(dir=0, dry=.6, seed=22, thick=.7), 1),
    ("glaze", SLATE, 1180, 1480, 260, 480, 1, dict(dry=.7, seed=23), .7),
    ("slab", PALE, 1400, 1500, 260, 520, 1, dict(dir=0, dry=.75, seed=24), 1),
    ("slab", MIST, 460, 1580, 290, 480, 1, dict(dir=0, dry=.4, seed=25, thick=.7), 1),
    ("drybrush", INK, -70, 1640, 560, 460, 1, dict(dry=.68, seed=26), 1),
    ("drybrush", BLUE, 180, 1560, 210, 460, 1, dict(dry=.8, seed=27), .7),
    ("scrape", INK, 375, 1290, 110, 760, 1, dict(dry=.72, seed=28), 1),
    # 厚盛りの白
    ("impasto", WHITE, 1140, 850, 520, 395, 1, dict(dir=0, seed=30), 1),
    ("impasto", WHITE, 880, 1010, 330, 235, 1, dict(dir=1, seed=31, dry=.4), 1),
    ("impasto", WHITE, 765, 1400, 330, 330, 1, dict(dir=1, seed=32, dry=.25), 1),
    ("drybrush", WHITE, 770, 1620, 320, 420, 1, dict(dry=.6, seed=33), 1),
    ("scrape", CHAR, 1330, 1090, 120, 80, 1, dict(dry=.93, seed=34), .7),
    # 縦の濃紺と青
    ("slab", NAVY, 370, -80, 260, 960, 1.15, dict(dir=0, dry=.42, seed=40), 1),
    ("drybrush", BLUE, 380, 130, 210, 520, 1, dict(dry=.88, seed=41), .5),
    ("scrape", PALE, 420, -40, 110, 270, 1, dict(dry=.9, seed=42), .85),
    ("scrape", MIST, 390, 690, 240, 130, 1, dict(dry=.9, seed=43), .8),
    ("slab", BLUE, 382, 800, 240, 520, 1, dict(dir=1, dry=.08, seed=44, thick=1.3), 1),
    ("drybrush", PALE, 470, 1330, 260, 270, 1, dict(dry=.55, seed=45), .9),
    # 境目をなじませる擦れ
    ("drybrush", WHITE, 230, 900, 150, 640, 1, dict(dry=.75, seed=60), .85),
    ("scrape", WHITE, 60, 1500, 340, 260, 1, dict(dry=.88, seed=61), .8),
    ("scrape", SLATE, 640, 700, 420, 240, 1, dict(dry=.92, seed=62), .5),
    ("drybrush", WHITE, 960, 860, 260, 230, 1, dict(dry=.7, seed=63), .8),
    ("drybrush", MIST, 1170, 1235, 330, 330, 1, dict(dry=.85, seed=64), .8),
    ("scrape", WHITE, 1330, 1450, 200, 420, 1, dict(dry=.86, seed=65), .7),
    ("scrape", CHAR, 740, 1650, 180, 330, 1, dict(dry=.9, seed=66), .7),
    ("drybrush", BEIGE, 930, 1560, 170, 420, 1, dict(dry=.85, seed=67), .6),
    ("glaze", SKY, 300, 1240, 420, 380, 1, dict(dry=.7, seed=68), .8),
    ("scrape", WHITE, 1080, 330, 160, 520, 1, dict(dry=.88, seed=69), .7),
    ("scrape", INK, 590, 560, 60, 420, 1, dict(dry=.9, seed=70), .9),
    # 稜線と飛沫
    ("ridge", WHITE, 1000, 380, 40, 640, 1, dict(line=6, seed=50), 1),
    ("ridge", WHITE, 880, 1405, 660, 40, 1, dict(line=5, seed=51, dir=1), 1),
    ("ridge", INK, 600, 1052, 330, 40, 1, dict(line=3, residue=1, dry=.55, seed=52, dir=1), 1),
    ("ridge", INK, 625, 820, 40, 420, 1, dict(line=4, residue=1, dry=.75, seed=53), .9),
    ("ridge", INK, 1300, 80, 40, 300, 1, dict(line=3, residue=1, dry=.75, seed=54), .7),
    ("ridge", CHAR, 0, 846, 370, 40, 1, dict(line=2, residue=1, dry=.7, seed=55, dir=1), .7),
    ("splatter", INK, 520, 1000, 420, 420, .8, dict(amount=.7, seed=56, drop=.8), 1),
    ("splatter", WHITE, 640, 1130, 300, 300, .6, dict(amount=.55, seed=57, drop=.9), 1),
    ("splatter", INK, 760, 1430, 380, 380, .6, dict(amount=.42, seed=58, drop=.7), .85),
]


def rgb(h):
    return [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)] + [1.0]


def main():
    graphs, _ = load()
    img = render(graphs["ground"], dict(seed=5))["color"][..., :3]
    img = cv2.resize(img, (H, H), interpolation=cv2.INTER_AREA)[:, :W].copy()
    for name, col, x, y, w, h, k, p, op in LAYERS:
        g, p = graphs[name], dict(p)
        if "width" in g.params: p["width"] = w / (1024.0 * k)
        if "height" in g.params: p["height"] = (max(w, h) if name == "ridge" else h) / (1024.0 * k)
        assert max(p.get("width", 0), p.get("height", 0)) <= 0.94, name
        t = render(g, p, [rgb(c) for c in col])["color"]
        n = int(round(1024 * k))
        t = np.dstack([t[..., :3] * t[..., 3:], t[..., 3]])
        t = cv2.resize(t, (n, n), interpolation=cv2.INTER_AREA) * op
        x0, y0 = int(x + w / 2 - n / 2), int(y + h / 2 - n / 2)
        a, b, c, d = max(x0, 0), max(y0, 0), min(x0 + n, W), min(y0 + n, H)
        s = t[b - y0:d - y0, a - x0:c - x0]
        img[b:d, a:c] = s[..., :3] + img[b:d, a:c] * (1 - s[..., 3:])
    cv2.imwrite(os.path.join(HERE, "composite.png"), np.uint8(np.clip(img, 0, 1)[..., ::-1] * 255 + .5))


if __name__ == "__main__":
    main()
