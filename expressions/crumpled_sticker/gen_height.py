# -*- coding: utf-8 -*-
"""
gen_height.py — くしゃくしゃステッカーの height を Python で生成する（SD の外で実行）

  pip install numpy scipy pillow
  python gen_height.py --seed 5 --size 2048
    → height_5.png   (16bit グレースケール。SD の build_sd.py が読み込む)
    → preview.png    (basecolor / height / normal の確認用)

しくみ:
  1. 折れ線をランダムウォークで描く（ほぼ直進＋ときどきカクッと折れる）
     - 主役: 中心から両方向へ伸びる長い折れ＋途中から枝分かれ
     - 中くらい: あちこちの折れ
     - 細かいクシャ: 6割を大きな折れの近くに寄せる
  2. 線に (振幅 × 端で消えるテーパー) を描き、複数半径のぼかしを足して
     「中心が鋭く外へなめらかに消える」断面にする
  3. 大きな膨らみ（低周波ノイズ）と紙の布目を足す
"""
import argparse
import random

import numpy as np
from scipy import ndimage as ndi
from PIL import Image, ImageDraw

# ------------------------------------------------------------------
# 調整用パラメータ（長さ・幅は画像サイズに対する比率）
# ------------------------------------------------------------------
MAIN_COUNT = 3              # 主役の折れの本数（中心から両方向に伸びる）
MAIN_HALF_LENGTH = (0.25, 0.45)
MAIN_WIDTH = 0.028
MAIN_AMP = (0.8, 1.2)
BRANCH_PROB = 0.6           # 主役の途中から枝が出る確率
BRANCH_LENGTH = (0.06, 0.18)

MID_COUNT = 10
MID_LENGTH = (0.10, 0.30)
MID_WIDTH = 0.018
MID_AMP = (0.25, 0.5)

SMALL_COUNT = 90
SMALL_LENGTH = (0.04, 0.14)
SMALL_WIDTH = 0.005
SMALL_AMP = (0.04, 0.11)
SMALL_CLUSTER = 0.6         # 大きな折れの近くに寄せる割合
SMALL_ALIGN = 0.5           # 寄せたシワの向きを近くの折れに揃える度合い（0〜1）
TWIN_OFFSET = 0.004         # 主役の折れに添える逆向きの細い線（折り目の段差）
TWIN_AMP = 0.15

SOFT_COUNT = 5               # 幅広でなだらかな折れ（シールが浮いたような波）
SOFT_LENGTH = (0.3, 0.6)
SOFT_WIDTH = 0.07
SOFT_AMP = (0.3, 0.5)

JITTER = 0.2                # 線の揺れ（大きいほどギザギザ）
KINK_PROB = 0.12            # カクッと折れる確率（1ステップあたり）
BULGE = 0.9                 # 大きな膨らみ
BULGE_FINE = 0.12
GRAIN = 0.03               # 紙の布目（height に足す量）


def noise(n, scale, seed):
    r = np.random.default_rng(seed).random((n, n))
    f = ndi.gaussian_filter(r, n / scale / 2.5, mode="wrap")
    return (f - f.min()) / (f.max() - f.min())


def walk(x, y, ang, length, step, jitter, angs=None):
    pts = [(x, y)]
    for _ in range(max(2, int(length / step))):
        ang += random.gauss(0, jitter * 0.35)
        if random.random() < KINK_PROB:
            ang += random.choice([1, -1]) * random.uniform(0.3, 0.7) * jitter / 0.2
        x += np.cos(ang) * step
        y += np.sin(ang) * step
        pts.append((x, y))
        if angs is not None:
            angs.append(ang)
    return pts


PROFILE_SHARP = ((0.0, 0.25), (0.25, 0.3), (0.6, 0.25), (1.5, 0.2))   # (半径の倍率, 重み)
PROFILE_SOFT = ((0.5, 0.4), (1.0, 0.35), (2.0, 0.25))


def crease_field(n, polys, width, profile=PROFILE_SHARP):
    img = Image.new("F", (n, n), 0)
    d = ImageDraw.Draw(img)
    lw = max(1, n // 1024)
    for pts, amp in polys:
        m = len(pts)
        for i in range(m - 1):
            t = min(max(i / (m - 1), 0.02), 0.98)
            taper = np.sin(np.pi * t) ** 0.7
            d.line([(pts[i][0] * n, pts[i][1] * n), (pts[i + 1][0] * n, pts[i + 1][1] * n)],
                   fill=float(amp * taper), width=lw)
    a = np.array(img) / lw
    w = width * n
    h = np.zeros((n, n))
    for k, wt in profile:
        s = max(w * k, 0.8 * n / 1024)
        h += wt * ndi.gaussian_filter(a, s, mode="wrap") * np.sqrt(2 * np.pi) * s
    return h


def generate(n, seed):
    random.seed(seed)
    rng = np.random.default_rng(seed)
    main, mid, small, twins, anchors = [], [], [], [], []

    for _ in range(MAIN_COUNT):
        x, y = random.uniform(0.15, 0.85), random.uniform(0.15, 0.85)
        ang = random.uniform(0, 2 * np.pi)
        amp = random.choice([1, -1]) * random.uniform(*MAIN_AMP)
        for dirn in (0, np.pi):
            angs = []
            pts = walk(x, y, ang + dirn, random.uniform(*MAIN_HALF_LENGTH), 0.012, JITTER, angs)
            main.append((pts, amp))
            # 折り目の段差：少しずらした逆向きの細い線
            side = random.choice([1, -1])
            twin = [(px - np.sin(a) * TWIN_OFFSET * side, py + np.cos(a) * TWIN_OFFSET * side)
                    for (px, py), a in zip(pts[1:], angs)]
            twins.append((twin, -amp * TWIN_AMP))
            anchors.extend((p, a) for p, a in zip(pts[1:], angs))
            for p in pts[3::6]:
                if random.random() < BRANCH_PROB:
                    b_ang = ang + dirn + random.choice([1, -1]) * random.uniform(0.6, 1.3)
                    mid.append((walk(p[0], p[1], b_ang, random.uniform(*BRANCH_LENGTH), 0.008, JITTER * 1.5),
                                amp * random.uniform(0.3, 0.6)))

    for _ in range(MID_COUNT):
        angs = []
        pts = walk(random.random(), random.random(), random.uniform(0, 2 * np.pi),
                   random.uniform(*MID_LENGTH), 0.01, JITTER, angs)
        anchors.extend((p, a) for p, a in zip(pts[1:], angs))
        mid.append((pts, random.choice([1, -1]) * random.uniform(*MID_AMP)))

    soft = []
    for _ in range(SOFT_COUNT):
        pts = walk(random.random(), random.random(), random.uniform(0, 2 * np.pi),
                   random.uniform(*SOFT_LENGTH), 0.02, JITTER * 0.5)
        soft.append((pts, random.choice([1, -1]) * random.uniform(*SOFT_AMP)))

    for _ in range(SMALL_COUNT):
        s_ang = random.uniform(0, 2 * np.pi)
        if random.random() < SMALL_CLUSTER:
            (ax, ay), a = random.choice(anchors)
            sx, sy = ax + random.gauss(0, 0.04), ay + random.gauss(0, 0.04)
            if random.random() < SMALL_ALIGN:
                s_ang = a + random.gauss(0, 0.35) + random.choice([0, np.pi])
        else:
            sx, sy = random.random(), random.random()
        pts = walk(sx, sy, s_ang, random.uniform(*SMALL_LENGTH), 0.006, JITTER)
        small.append((pts, random.choice([1, -1]) * random.uniform(*SMALL_AMP)))

    h = (crease_field(n, main, MAIN_WIDTH) + crease_field(n, twins, SMALL_WIDTH)
         + crease_field(n, mid, MID_WIDTH) + crease_field(n, soft, SOFT_WIDTH, PROFILE_SOFT)
         + crease_field(n, small, SMALL_WIDTH))
    h += (noise(n, 1.5, seed + 30) - 0.5) * BULGE
    h += (noise(n, 7, seed + 40) - 0.5) * BULGE_FINE

    g = rng.normal(0, 1, (n, n))
    s = n / 1024
    fabric = ndi.gaussian_filter(g, (0.6 * s, 2.5 * s)) + ndi.gaussian_filter(g[::-1], (2.5 * s, 0.6 * s))
    h += fabric / (fabric.std() + 1e-9) * GRAIN * 0.15
    return h


def to_unit(h):
    return (h - h.min()) / (h.max() - h.min())


def preview(h, path):
    n = h.shape[0]
    hh = ndi.gaussian_filter(h, 0.5 * n / 1024)
    gy, gx = np.gradient(hh * n / 100 * 1.8)
    nrm = np.dstack([-gx, gy, np.ones_like(h)])
    nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
    L = np.array([-0.45, 0.5, 0.74]); L /= np.linalg.norm(L)
    H = L + [0, 0, 1]; H /= np.linalg.norm(H)
    d = np.clip(nrm @ L, 0, 1) / L[2]
    spec = np.clip(nrm @ H, 0, 1) ** 30
    col = np.clip(np.array([0.91, 0.84, 0.27]) * (0.5 + 0.5 * d[..., None]) + spec[..., None] * 0.15, 0, 1)
    yy, xx = np.mgrid[0:n, 0:n] / n - 0.5
    sq = ((np.abs(xx) < 0.46) & (np.abs(yy) < 0.31)).astype(float)
    mask = np.clip((ndi.gaussian_filter(sq, 6 * n / 1024) - 0.5) * 12 + 0.5, 0, 1)[..., None]
    comp = 1 - mask + col * mask
    strip = np.concatenate([(p * 255).astype(np.uint8)
                            for p in (comp, np.dstack([to_unit(h)] * 3), nrm * 0.5 + 0.5)], 1)
    Image.fromarray(strip).resize((1536, 512), Image.LANCZOS).save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--out", default=None, help="出力 PNG（省略時 height_<seed>.png）")
    ap.add_argument("--no-preview", action="store_true")
    a = ap.parse_args()

    h = generate(a.size, a.seed)
    out = a.out or "height_%d.png" % a.seed
    Image.fromarray((to_unit(h) * 65535).astype(np.uint16)).save(out)
    print("saved", out)
    if not a.no_preview:
        preview(h, "preview.png")
        print("saved preview.png")


if __name__ == "__main__":
    main()
