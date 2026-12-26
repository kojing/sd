# -*- coding: utf-8 -*-
"""
compose_demo.py — 7種の素材だけを重ねて、墨の刷毛による構成を作る例
  python compose_demo.py   → composite.png
重ね方は「通常」のアルファ合成のみ。上の行から順に下→上へ重なる。
"""
import os
import cv2
import numpy as np
from simulate import load, render, HERE

W, H = 1600, 1600
# (素材, 中心x, 中心y, 幅, 長さ, 角度（時計回り）, 拡大率, スライダー, 不透明度)
LAYERS = [
    # 右の縦: 擦れ筋の上に墨だまり
    ("dry",   1120, 700, 430, 1560, 0, 1.75, dict(grain=.42, load=.24, fade=.35, seed=3), .9),
    ("pool",  1120, 930, 410, 560, 0, 1.2, dict(grain=.7, slant=.25, amount=.95, seed=4), 1),
    ("pool",  1080, 830, 330, 460, 0, 1.0, dict(grain=.8, slant=.3, amount=.9, seed=9), 1),
    # 左上から降りる濃い面
    ("slit",  690, 760, 560, 1120, 0, 1.35, dict(grain=.8, slit=.55, wet=.7, seed=6), 1),
    ("dry",   392, 760, 50, 1120, 0, 1.35, dict(grain=.8, load=.5, fade=.1, seed=7), .9),
    # 右上から左下へ: 擦れ→べた
    ("flood", 860, 800, 400, 1290, 43, 1.5, dict(grain=.5, load=.24, turn=.36, spread=.6, rail=.6, seed=8), 1),
    # 左下の斜め
    ("hatch", 560, 1300, 330, 900, 57, 1.0, dict(load=.62, fade=.35, seed=11), 1),
    ("slit",  470, 1235, 90, 560, 57, 1.0, dict(slit=.6, wet=.8, seed=12), 1),
    ("flood", 590, 1190, 170, 520, 43, 1.0, dict(load=.4, turn=.15, spread=.9, seed=14), 1),
    # 右下に短い一刷き
    ("hatch", 1290, 1390, 120, 330, 98, 1.0, dict(load=.35, fade=.8, seed=15), .9),
    ("speck", 1180, 1180, 0, 0, 0, .8, dict(amount=.12, drop=1.1, seed=16), 1),
    ("speck", 330, 420, 0, 0, 20, .6, dict(amount=.10, seed=18), 1),
]


def main():
    graphs, _ = load()
    img = render(graphs["paper"])["color"][..., :3]
    img = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA).copy()
    for name, cx, cy, w, h, ang, k, p, op in LAYERS:
        g, p = graphs[name], dict(p)
        if "width" in g.params:
            p.update(width=w / (1024.0 * k), height=h / (1024.0 * k))
            assert max(p["width"], p["height"]) <= 0.94, name
        t = render(g, p)["color"]
        t = np.dstack([t[..., :3] * t[..., 3:], t[..., 3]])
        n = int(round(1024 * k))
        t = cv2.resize(t, (n, n), interpolation=cv2.INTER_AREA)
        m = cv2.getRotationMatrix2D((n / 2 - .5, n / 2 - .5), -ang, 1.0)
        m[:, 2] += (cx - n / 2, cy - n / 2)
        s = np.clip(cv2.warpAffine(t, m, (W, H), flags=cv2.INTER_CUBIC), 0, 1) * op
        img = s[..., :3] + img * (1 - s[..., 3:])
    cv2.imwrite(os.path.join(HERE, "composite.png"), np.uint8(np.clip(img, 0, 1)[..., ::-1] * 255 + .5))


if __name__ == "__main__":
    main()
