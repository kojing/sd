# -*- coding: utf-8 -*-
"""
gen_height.py — ジェッソの塗り跡の height を Python で生成する（SD の外で実行）

  pip install numpy scipy pillow
  python gen_height.py --seed 3 --size 2048                 # ストロークを自動生成
  python gen_height.py --path stroke.json --size 2048        # 手描き指定のストローク
    → height_<name>.png (16bit) / preview.png

stroke.json の形式（座標は 0〜1、左上原点。複数ストローク可、後に書いたものが上に乗る）:
  {"strokes": [{"points": [[0.0,0.3],[0.2,0.25],...], "width": 0.08}]}

しくみ:
  ストローク
    - パスを短い区間に分け、区間ごとに中心線への最近点から（進行位置, 横位置）を求めて塗る
      （急カーブでも筋が扇状に破綻せず、カーブに沿って回り込む）
    - 後の区間が前の塗りを上書きし、別の周回の塗りの上では下の厚みを一部残して「上に乗る」
    - 断面 = 平らめの厚み ＋ 両端に押し出された土手 ＋ 毛の筋（ストローク方向に走る溝）
    - 終端は絵の具が切れてかすれる
  下地
    - ridged ノイズの尾根を、低周波で決まる高さで頭打ちにして
      「コテで均した平らな面＋ところどころ引き上げられた細かい尾根」にする
"""
import argparse
import json
import os
import random

import numpy as np
from scipy import ndimage as ndi
from PIL import Image

# ------------------------------------------------------------------
# 調整用パラメータ（長さ・幅は画像サイズに対する比率）
# ------------------------------------------------------------------
# 自動ストローク（ループしながら斜めに進む）
AUTO_START = (-0.08, 0.18)
AUTO_END = (1.08, 0.72)
AUTO_LOOPS = 5.0
AUTO_LOOP_SIZE = (0.07, 0.34)   # ループの大きさ（進行方向, 横方向）
AUTO_WIDTH = 0.16

THICKNESS = 1.0                 # 塗りの厚み
EDGE_RIDGE = 0.25               # 両端の土手
EDGE_RIDGE_WIDTH = 0.12
BRISTLE = 0.09                  # 毛の筋の深さ
BRISTLE_FREQ = 30               # 筋の本数の目安
WIDTH_WOBBLE = 0.08             # 幅の揺らぎ（ゆっくり）
EDGE_JITTER = 0.04              # 縁のギザつき（細かく）
BRISTLE_FINE = 0.05             # 細かい毛の筋
LUMP = 0.25                     # 塗りムラ（厚みのでこぼこ）
OVERLAP_KEEP = 0.55             # 重なったとき下の厚みを残す割合
DRY_START = 0.85                # この位置（0〜1）から終端に向けてかすれる
OVERLAP_NEAR = 4.5              # 進行方向にこれ（ブラシ幅の半分×倍率）以内の重なりは同じ塗りとしてつなぐ
OVERLAP_FAR = 6.0               # これ以上離れた重なりは別の周回として上に乗る
CHUNK_LEN = 2.0                 # 区間の長さ（ブラシ幅に対する倍率）。小さいほど重なりの段差が細かく出る

BG_AMP = 0.14                   # 下地の凹凸
BG_SCALE = 30
BG_FLAT = 0.55                  # 尾根が出る範囲の広さ（0〜1）


def noise(n, scale, seed):
    r = np.random.default_rng(seed).random((n, n))
    f = ndi.gaussian_filter(r, n / scale / 2.5, mode="wrap")
    return (f - f.min()) / (f.max() - f.min())


def noise1d(length, scale, seed):
    r = np.random.default_rng(seed).normal(0, 1, length)
    f = ndi.gaussian_filter1d(r, max(length / scale / 2.5, 0.5), mode="wrap")
    return f / (np.abs(f).max() + 1e-9)


# ------------------------------------------------------------------
# パス
# ------------------------------------------------------------------
def auto_path():
    (x0, y0), (x1, y1) = AUTO_START, AUTO_END
    d = np.array([x1 - x0, y1 - y0]); L = np.linalg.norm(d); d /= L
    nrm = np.array([-d[1], d[0]])
    t = np.linspace(0, 1, 2000)
    w = 2 * np.pi * AUTO_LOOPS * t
    a, b = AUTO_LOOP_SIZE
    jit = noise1d(2000, 8, 99) * 0.15
    along = t * L + a * np.sin(w) * (1 + jit)
    across = b * np.cos(w) * (1 + jit) * 0.5
    pts = np.array([x0, y0]) + along[:, None] * d + across[:, None] * nrm
    return [{"points": pts.tolist(), "width": AUTO_WIDTH}]


def resample(points, n, step_px):
    p = np.asarray(points, float) * n
    # Catmull-Rom で滑らかにしてから等間隔に
    if len(p) >= 4:
        q = [p[0]]
        P = np.vstack([p[0], p, p[-1]])
        for i in range(1, len(P) - 2):
            for s in np.linspace(0, 1, 12, endpoint=False)[1:]:
                p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
                q.append(0.5 * ((2 * p1) + (-p0 + p2) * s + (2 * p0 - 5 * p1 + 4 * p2 - p3) * s * s
                                + (-p0 + 3 * p1 - 3 * p2 + p3) * s ** 3))
            q.append(P[i + 1])
        p = np.array(q)
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(seg)])
    m = max(2, int(s[-1] / step_px))
    si = np.linspace(0, s[-1], m)
    x = np.interp(si, s, p[:, 0]); y = np.interp(si, s, p[:, 1])
    return np.stack([x, y], 1)


# ------------------------------------------------------------------
# ストローク
# ------------------------------------------------------------------
def paint_strokes(n, strokes, seed):
    """ストロークを短い区間（チャンク）に分け、各チャンクは中心線への最近点で
    (t: 進行位置, v: 横方向) を求めて塗る。後のチャンクが前の塗りを上書きし、
    2つ以上前のチャンクの塗りの上では下の厚みを一部残して上に乗る。"""
    h = np.zeros((n, n))
    lumpmap = noise(n, 10, seed + 500) * 0.6 + noise(n, 25, seed + 501) * 0.4
    owner = np.full((n, n), -10 ** 9, dtype=np.int64)   # 最後に塗ったサンプル番号（全ストローク通し）
    cov_all = np.zeros((n, n))
    base = 0
    for si, st in enumerate(strokes):
        step = 1.0 * n / 1024
        P = resample(st["points"], n, step)
        m = len(P)
        W = st.get("width", AUTO_WIDTH) * n / 2
        D = np.gradient(P, axis=0)
        D = ndi.gaussian_filter1d(D, 3, axis=0)
        D /= np.linalg.norm(D, axis=1, keepdims=True) + 1e-9
        wob = (1 + WIDTH_WOBBLE * noise1d(m, m / (W * 4) + 1, seed + si)
               + EDGE_JITTER * noise1d(m, m / (W * 0.4) + 1, seed + si + 3))
        press = 1 + 0.15 * noise1d(m, m / (W * 8) + 1, seed + si + 7)
        B = noise1d(4096, BRISTLE_FREQ * 4, seed + si + 13)     # 毛の筋（横方向の 1D 信号）
        Bf = noise1d(4096, BRISTLE_FREQ * 14, seed + si + 15)   # 細かい毛の筋
        B2 = noise1d(4096, BRISTLE_FREQ * 1.5, seed + si + 17)  # かすれ用
        drift = noise1d(m, 6, seed + si + 21) * 0.05            # 筋が少しずつ流れる
        clen = int(CHUNK_LEN * W / step)
        R = int(W * (1 + WIDTH_WOBBLE) + 3)
        for c0 in range(0, m - 1, clen):
            c1 = min(m, c0 + clen + 1)
            Q = P[c0:c1]
            x0 = int(max(Q[:, 0].min() - R, 0)); x1 = int(min(Q[:, 0].max() + R + 1, n))
            y0 = int(max(Q[:, 1].min() - R, 0)); y1 = int(min(Q[:, 1].max() + R + 1, n))
            if x0 >= x1 or y0 >= y1:
                continue
            bw, bh = x1 - x0, y1 - y0
            idx_img = np.full((bh, bw), -1, dtype=np.int64)
            qi = np.round(Q - [x0, y0]).astype(int)
            ok = (qi[:, 0] >= 0) & (qi[:, 0] < bw) & (qi[:, 1] >= 0) & (qi[:, 1] < bh)
            idx_img[qi[ok, 1], qi[ok, 0]] = np.arange(c0, c1)[ok]
            if not ok.any():
                continue
            dist, (iy, ix) = ndi.distance_transform_edt(idx_img < 0, return_indices=True)
            k = idx_img[iy, ix]
            ys, xs = np.mgrid[y0:y1, x0:x1]
            dx = xs - P[k, 0]; dy = ys - P[k, 1]
            u = dx * D[k, 0] + dy * D[k, 1]
            v = (-dx * D[k, 1] + dy * D[k, 0]) / (W * wob[k])
            # 区間の両端より外側は塗らない（隣の区間が受け持つ）。ストロークの始点・終点は平筆の端で切る
            av = np.abs(v)
            cov = (av <= 1) & ~((k == c0) & (u < -0.5)) & ~((k == c1 - 1) & (u > 0.5))
            t = k / (m - 1)
            dryv = np.clip((t - DRY_START) / (1 - DRY_START), 0, 1)
            vi_d = ((v + 1) * 0.5 * 4095).clip(0, 4095).astype(int)
            cov &= (B2[vi_d] * 0.5 + 0.5) >= dryv * 1.1
            if not cov.any():
                continue
            vi = (((v + drift[k] + 1) * 0.5) * 4095).clip(0, 4095).astype(int)
            prof = THICKNESS * press[k] * np.clip(1 - av ** 2.5, 0, 1) ** 0.6
            ridge = EDGE_RIDGE * np.exp(-((av - (1 - EDGE_RIDGE_WIDTH)) / EDGE_RIDGE_WIDTH) ** 2)
            groove = (BRISTLE * B[vi] + BRISTLE_FINE * Bf[vi]) * (0.6 + 0.4 * av)
            lump = LUMP * (lumpmap[y0:y1, x0:x1] - 0.5)
            end = np.sqrt(1 - dryv)
            val = (prof * (1 + lump) + ridge + groove) * end
            sl = (slice(y0, y1), slice(x0, x1))
            hw = h[sl]; ow = owner[sl]
            # 下の塗りとの「進行方向の距離」で、同じ周回の続き（なめらかにつなぐ）か
            # 別の周回（上に乗る）かを連続的に切り替える
            arc = np.abs(base + k - ow) * step
            wgt = np.clip((arc - OVERLAP_NEAR * W) / (OVERLAP_FAR * W - OVERLAP_NEAR * W), 0, 1)
            newv = (1 - wgt) * np.maximum(val, hw) + wgt * (val + hw * OVERLAP_KEEP)
            hw[cov] = newv[cov]
            ow[cov] = base + k[cov]
            cov_all[sl][cov] = 1
        base += m + 10 ** 6
    return h, cov_all


# ------------------------------------------------------------------
# 下地
# ------------------------------------------------------------------
def background(n, seed):
    """均した平らな面に、コテを離したときに引き上げられた細かい尾根（ひび状）が散る"""
    ys, xs = np.mgrid[0:n, 0:n].astype(float)
    lines = np.zeros((n, n))
    for o, (sc, amp) in enumerate(((BG_SCALE, 1.0), (BG_SCALE * 2.3, 0.7), (BG_SCALE * 5, 0.4))):
        nn = noise(n, sc, seed + 100 + o)
        wx = (noise(n, sc / 3, seed + 200 + o) - 0.5) * n / sc * 0.35
        wy = (noise(n, sc / 3, seed + 300 + o) - 0.5) * n / sc * 0.35
        nn = ndi.map_coordinates(nn, [(ys + wy) % n, (xs + wx) % n], order=1, mode="wrap")
        lines += amp * (1 - np.abs(nn * 2 - 1)) ** 18
    patch = np.clip((noise(n, 5, seed + 400) - (1 - BG_FLAT)) * 3, 0, 1)   # 尾根が出る場所
    flat = (noise(n, 3, seed + 410) - 0.5) * 0.25 + (noise(n, 40, seed + 420) - 0.5) * 0.06
    return (lines * (0.25 + 0.75 * patch) + flat) * BG_AMP


# ------------------------------------------------------------------
def generate(n, seed, strokes):
    random.seed(seed)
    stroke_h, cov = paint_strokes(n, strokes, seed)
    bg = background(n, seed)
    covs = ndi.gaussian_filter(cov, 3.5 * n / 1024)
    stroke_h = ndi.gaussian_filter(stroke_h, 1.5 * n / 1024)
    h = bg * (1 - covs * 0.85) + stroke_h * covs
    # 塗りの縁は下地に少しなじむ
    return h


def to_unit(h):
    return (h - h.min()) / (h.max() - h.min() + 1e-9)


def render(h, light=(-0.35, -0.6, 0.72), strength=0.9):
    n = h.shape[0]
    gy, gx = np.gradient(h * n / 100 * strength)
    nrm = np.dstack([-gx, -gy, np.ones_like(h)])
    nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
    L = np.array(light, float); L /= np.linalg.norm(L)
    d = np.clip(nrm @ L, 0, 1) / L[2]
    ao = np.clip(1 - (ndi.gaussian_filter(h, 8 * n / 1024) - h) * 0.8, 0.7, 1)
    c = np.clip((0.5 + 0.42 * d) * ao, 0, 1)
    rgb = np.dstack([c * 0.97, c * 0.97, c * 0.98])
    return rgb, nrm


def preview(h, path):
    rgb, nrm = render(h)
    strip = np.concatenate([(p * 255).astype(np.uint8)
                            for p in (rgb, np.dstack([to_unit(h)] * 3), nrm * 0.5 + 0.5)], 1)
    Image.fromarray(strip).resize((1536, 512), Image.LANCZOS).save(path)
    return rgb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--path", default=None, help="手描きストロークの JSON")
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-preview", action="store_true")
    a = ap.parse_args()

    if a.path:
        with open(a.path, encoding="utf-8") as f:
            strokes = json.load(f)["strokes"]
        name = os.path.splitext(os.path.basename(a.path))[0]
    else:
        strokes = auto_path()
        name = str(a.seed)
    h = generate(a.size, a.seed, strokes)
    out = a.out or "height_%s.png" % name
    Image.fromarray((to_unit(h) * 65535).astype(np.uint16)).save(out)
    print("saved", out)
    if not a.no_preview:
        preview(h, "preview.png")
        print("saved preview.png")


if __name__ == "__main__":
    main()
