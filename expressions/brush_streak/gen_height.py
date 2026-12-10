# -*- coding: utf-8 -*-
"""
gen_height.py — 黒地にのせた白い絵の具の筆跡（毛の筋・かすれ・塗りだまり）を生成する

  pip install numpy scipy pillow
  python gen_height.py --seed 2 --size 2048             # 自動レイアウト
  python gen_height.py --path strokes.json --size 2048   # 手描き指定
    → height_<name>.png (16bit) / alpha_<name>.png (16bit) / preview.png

strokes.json（座標 0〜1、左上原点。後のストロークが上に乗る。points 以外は省略可）:
  {"strokes": [{"points": [[0.1,0.8],[0.5,0.5],[0.9,0.2]],
                "width": 0.2, "load": 1.0, "dry_in": 0.08, "dry_out": 0.35, "blob": 0.8}]}
    width  : 筆の幅
    load   : 絵の具の量（厚み）
    dry_in : 描き始めのかすれの長さ（0〜1）
    dry_out: 描き終わりのかすれの長さ（0〜1）
    blob   : 描き始めの塗りだまりの大きさ（0 で無し）

しくみ:
  - 進行方向に沿った座標 (t, v) をストロークごとに求める（中心線への最近点）
  - 絵の具の量は描き始めが最大で、進むほど減る。量が足りない所は毛の筋の高い所だけが残り、
    かすれて筋状にばらける（端ほどかすれやすく、かすれた所は筋が扇状に広がる）
  - 厚み = 平らめの断面 × 量 ＋ 毛の筋（太・細）＋ 縁の土手 ＋ 塗りだまり
  - 薄い所は半透明（alpha）になり、キャンバスの布目を拾う
"""
import argparse
import json
import os
import random

import numpy as np
from scipy import ndimage as ndi
from PIL import Image

# ------------------------------------------------------------------
# 調整用パラメータ
# ------------------------------------------------------------------
AUTO_COUNT = 6                  # 自動レイアウトのストローク本数
AUTO_ANGLE = -32                # 進行方向（度。0 が右、マイナスで右上がり）
AUTO_SPREAD = 0.5              # ストロークを並べる幅（進行方向と直交）
AUTO_LENGTH = (0.55, 0.85)
AUTO_WIDTH = (0.14, 0.24)

BRISTLE = 0.14                  # 毛の筋の深さ
BRISTLE_FREQ = 60               # 筋の細かさ（太い筋）
BRISTLE_FINE = 0.07             # 細かい筋の深さ
BRISTLE_FINE_FREQ = 400
EDGE_RIDGE = 0.25               # 縁の土手
EDGE_DRY = 0.35                 # 縁のかすれやすさ（0〜1）
SPLAY = 0.25                    # かすれた所で筋が広がる量
WOBBLE = 0.06                   # 幅の揺らぎ
LUMP = 0.3                      # 厚みのムラ
SMOOTH = 0.85                    # 厚い所で筋がならされる度合い（0〜1）
CAP_LEN = 0.7                   # 描き始めの丸みの奥行き（1 で半円）
TONGUE = 0.25                   # 縁から横に張り出す塗りの舌の大きさ
OVERLAP_KEEP = 0.3              # 重なったとき下の厚みを残す割合
THIN_ALPHA = 0.25               # この厚み以下は半透明になる
WEAVE = 0.04                    # 薄い所に出るキャンバスの布目
CHUNK_LEN = 2.0


def noise(n, scale, seed):
    r = np.random.default_rng(seed).random((n, n))
    f = ndi.gaussian_filter(r, n / scale / 2.5, mode="wrap")
    return (f - f.min()) / (f.max() - f.min())


def noise1d(length, scale, seed):
    r = np.random.default_rng(seed).normal(0, 1, length)
    f = ndi.gaussian_filter1d(r, max(length / scale / 2.5, 0.5), mode="wrap")
    return f / (np.abs(f).max() + 1e-9)


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a + 1e-9), 0, 1)
    return t * t * (3 - 2 * t)


# ------------------------------------------------------------------
# パス
# ------------------------------------------------------------------
def auto_strokes(seed):
    rnd = random.Random(seed)
    a = np.radians(AUTO_ANGLE)
    d = np.array([np.cos(a), np.sin(a)])
    nrm = np.array([-d[1], d[0]])
    strokes = []
    offs = np.linspace(-AUTO_SPREAD / 2, AUTO_SPREAD / 2, AUTO_COUNT)
    order = list(range(AUTO_COUNT)); rnd.shuffle(order)
    for i in order:
        L = rnd.uniform(*AUTO_LENGTH)
        c = np.array([0.5, 0.5]) + nrm * (offs[i] + rnd.uniform(-0.05, 0.05)) + d * rnd.uniform(-0.15, 0.15)
        bend = rnd.uniform(-0.06, 0.06)
        ang = rnd.uniform(-0.06, 0.06)
        dd = np.array([np.cos(a + ang), np.sin(a + ang)]); nn = np.array([-dd[1], dd[0]])
        pts = [(c + dd * (s - 0.5) * L + nn * bend * (1 - (2 * s - 1) ** 2)).tolist()
               for s in np.linspace(0, 1, 6)]
        strokes.append({"points": pts, "width": rnd.uniform(*AUTO_WIDTH),
                        "load": rnd.uniform(0.8, 1.2), "dry_in": rnd.choice([0.0, rnd.uniform(0.08, 0.2)]),
                        "dry_out": rnd.uniform(0.25, 0.5), "blob": rnd.choice([0, 0, 0.6, 1.0])})
    return strokes


def resample(points, n, step_px):
    p = np.asarray(points, float) * n
    if len(p) >= 3:
        q = [p[0]]
        P = np.vstack([p[0], p, p[-1]])
        for i in range(1, len(P) - 2):
            for s in np.linspace(0, 1, 16, endpoint=False)[1:]:
                p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
                q.append(0.5 * ((2 * p1) + (-p0 + p2) * s + (2 * p0 - 5 * p1 + 4 * p2 - p3) * s * s
                                + (-p0 + 3 * p1 - 3 * p2 + p3) * s ** 3))
            q.append(P[i + 1])
        p = np.array(q)
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(seg)])
    m = max(2, int(s[-1] / step_px))
    si = np.linspace(0, s[-1], m)
    return np.stack([np.interp(si, s, p[:, 0]), np.interp(si, s, p[:, 1])], 1)


# ------------------------------------------------------------------
# ストローク
# ------------------------------------------------------------------
def paint(n, strokes, seed):
    h = np.zeros((n, n))
    alpha = np.zeros((n, n))
    lumpmap = noise(n, 8, seed + 500) * 0.6 + noise(n, 22, seed + 501) * 0.4
    step = n / 1024
    for si, st in enumerate(strokes):
        rs = seed * 100 + si
        P = resample(st["points"], n, step)
        m = len(P)
        W = st.get("width", 0.18) * n / 2
        load = st.get("load", 1.0)
        dry_in = max(st.get("dry_in", 0.0), 1e-3)
        dry_out = max(st.get("dry_out", 0.35), 1e-3)
        blob = st.get("blob", 0.0)
        D = ndi.gaussian_filter1d(np.gradient(P, axis=0), 3, axis=0)
        D /= np.linalg.norm(D, axis=1, keepdims=True) + 1e-9
        wob = 1 + WOBBLE * noise1d(m, m / (W * 3) + 1, rs + 1) + 0.025 * noise1d(m, m / (W * 0.3) + 1, rs + 2)
        # 縁の張り出し（ところどころ片側に舌のように出る）
        rr = np.random.default_rng(rs + 9)
        tongue_p = np.zeros(m); tongue_m = np.zeros(m)
        for _ in range(rr.integers(1, 4)):
            c = rr.uniform(0.15, 0.85) * m; wdt = rr.uniform(0.03, 0.08) * m
            prof_t = np.exp(-((np.arange(m) - c) / wdt) ** 2) * rr.uniform(0.5, 1.0) * TONGUE
            (tongue_p if rr.random() < 0.5 else tongue_m)[:] += prof_t
        sm_t = noise1d(m, m / (W * 2) + 1, rs + 10) * 0.5 + 0.5        # なめらかな区間
        capn = noise1d(256, 6, rs + 11)
        laneB = noise1d(8192, 5, rs + 12)                               # 帯状のなめらかさ                                # 描き始めの丸みのいびつさ
        Bc = noise1d(8192, BRISTLE_FREQ * 2, rs + 3)          # 太い筋
        Bf = noise1d(8192, BRISTLE_FINE_FREQ * 2, rs + 4)     # 細かい筋
        Bd = noise1d(8192, BRISTLE_FREQ * 1.2, rs + 5) * 0.7 + noise1d(8192, BRISTLE_FREQ * 4, rs + 8) * 0.3   # かすれの残り方（束になって残る）
        flow = noise1d(m, 4, rs + 6) * 0.03                   # 筋のゆるい流れ
        clen = int(CHUNK_LEN * W / step)
        R = int(W * (1 + SPLAY + WOBBLE + TONGUE + 0.05) + 4)
        for c0 in range(0, m - 1, clen):
            c1 = min(m, c0 + clen + 9)   # 隣の区間と少し重ねて継ぎ目を消す
            Q = P[c0:c1]
            x0 = int(max(Q[:, 0].min() - R, 0)); x1 = int(min(Q[:, 0].max() + R + 1, n))
            y0 = int(max(Q[:, 1].min() - R, 0)); y1 = int(min(Q[:, 1].max() + R + 1, n))
            if x0 >= x1 or y0 >= y1:
                continue
            bw, bh = x1 - x0, y1 - y0
            idx = np.full((bh, bw), -1, dtype=np.int64)
            qi = np.round(Q - [x0, y0]).astype(int)
            ok = (qi[:, 0] >= 0) & (qi[:, 0] < bw) & (qi[:, 1] >= 0) & (qi[:, 1] < bh)
            if not ok.any():
                continue
            idx[qi[ok, 1], qi[ok, 0]] = np.arange(c0, c1)[ok]
            _, (iy, ix) = ndi.distance_transform_edt(idx < 0, return_indices=True)
            k = idx[iy, ix]
            ys, xs = np.mgrid[y0:y1, x0:x1]
            dx = xs - P[k, 0]; dy = ys - P[k, 1]
            u = dx * D[k, 0] + dy * D[k, 1]
            t = k / (m - 1)
            # かすれ度合い（0=たっぷり, 1=完全にかすれ）
            dry_s = (1 - smoothstep(0, dry_in, t)) if dry_in > 0.005 else np.zeros_like(t)
            dry = np.maximum(dry_s, smoothstep(1 - dry_out, 1, t))
            # かすれた所は筋が扇状に広がる
            vraw = (-dx * D[k, 1] + dy * D[k, 0]) / W
            ext = np.where(vraw > 0, 1 + tongue_p[k], 1 + tongue_m[k])
            vw = vraw / (wob[k] * ext)
            v = vw / (1 + SPLAY * dry)
            av_w = np.abs(vw)
            cov = av_w <= 1 + SPLAY * dry
            # 区間の両端より外側は隣の区間が受け持つ。ただしストロークの描き始めは丸く、描き終わりは切る
            # （同じ画素に複数サンプルが落ちると番号が上書きされるので、端の判定は数サンプル幅で行う）
            head = k <= c0 + 3
            tail = k >= c1 - 4
            if c0 == 0:
                cap_r = 1 + 0.2 * capn[np.clip(((np.arctan2(vw, u / W) + np.pi) / (2 * np.pi) * 255).astype(int), 0, 255)]
                cov &= ~(head & (u < 0)) | (np.hypot(u / (W * CAP_LEN), vw) <= cap_r)
            else:
                cov &= ~(head & (u < -0.5))
            cov &= ~(tail & (u > (0 if c1 >= m else 0.5)))
            av = np.clip(np.abs(v), 0, 1.5)
            # 毛の筋は幅の揺らぎに引きずられず、ほぼまっすぐ走る
            vb = vraw / (1 + SPLAY * dry)
            vi = (((vb + flow[k] + 1.5) / 3) * 8191).clip(0, 8191).astype(int)
            # 縁ほどかすれやすい
            dry_e = np.clip(dry + EDGE_DRY * smoothstep(0.75, 1.05, av), 0, 1.2)
            keep = (Bd[vi] * 0.5 + 0.5) * 0.85 + 0.15 * (Bf[vi] * 0.5 + 0.5)
            cov &= keep > dry_e * 0.95
            if not cov.any():
                continue
            amount = load * (1 - 0.45 * t) * (1 - dry_e * 0.75)
            prof = np.clip(1 - np.minimum(av, 1) ** 3, 0, 1) ** 0.4
            lane = smoothstep(-0.2, 0.5, laneB[vi])                # なめらかに均された帯
            smooth = SMOOTH * np.clip(amount * 1.2 - 0.3, 0, 1) * np.clip(0.2 + 0.9 * sm_t[k] * lane + 0.3 * lane, 0, 1)
            groove = (BRISTLE * Bc[vi] + BRISTLE_FINE * Bf[vi]) * (1 - smooth)
            ridge = EDGE_RIDGE * np.exp(-((av - 0.88) / 0.1) ** 2) * (1 - dry_e)
            lump = 1 + LUMP * (lumpmap[y0:y1, x0:x1] - 0.5) * 2
            # 描き始めの塗りだまり（片側に寄る）
            bl = 0
            if blob > 0:
                side = 0.35 if si % 2 else -0.35
                bl = blob * np.exp(-(((t - 0.06) / 0.07) ** 2) - ((v - side) / 0.5) ** 2) * 1.5
            val = np.maximum(amount * prof * lump + groove * amount + ridge + bl, 0.02)
            al = np.clip(val / THIN_ALPHA, 0, 1)
            sl = (slice(y0, y1), slice(x0, x1))
            hw = h[sl]; aw = alpha[sl]
            # 同じストローク内は高い方を採り、別ストロークの上では下の厚みを一部残して乗る
            ow = owner[sl]
            same = ow == si
            newh = np.where(same, np.maximum(val, hw), val + hw * OVERLAP_KEEP * aw)
            hw[cov] = newh[cov]
            aw[cov] = np.maximum(aw[cov], al[cov])
            ow[cov] = si
    return h, alpha


owner = None


def weave(n):
    ys, xs = np.mgrid[0:n, 0:n].astype(float)
    f = n / 1024 * 4.0
    return (np.sin(xs / f * np.pi) * np.sin(ys / f * np.pi)) * 0.5 + 0.5


def generate(n, seed, strokes):
    global owner
    owner = np.full((n, n), -1, dtype=np.int64)
    random.seed(seed)
    h, a = paint(n, strokes, seed)
    h = ndi.gaussian_filter(h, 1.0 * n / 1024)
    a = ndi.gaussian_filter(a, 0.6 * n / 1024)
    thin = 1 - np.clip(h / (THIN_ALPHA * 2), 0, 1)
    h = h + WEAVE * weave(n) * thin * a
    return h, a


def to_unit(h):
    return (h - h.min()) / (h.max() - h.min() + 1e-9)


def render(h, a, light=(-0.4, -0.55, 0.73), strength=1.6):
    n = h.shape[0]
    gy, gx = np.gradient(h * n / 100 * strength)
    nrm = np.dstack([-gx, -gy, np.ones_like(h)])
    nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
    L = np.array(light, float); L /= np.linalg.norm(L)
    Hv = L + [0, 0, 1]; Hv /= np.linalg.norm(Hv)
    d = np.clip(nrm @ L, 0, 1) / L[2]
    spec = np.clip(nrm @ Hv, 0, 1) ** 40
    ao = np.clip(1 - (ndi.gaussian_filter(h, 4 * n / 1024) - h) * 1.0, 0.55, 1)
    c = np.clip((0.42 + 0.5 * d) * ao + spec * 0.2, 0, 1)
    rgb = np.dstack([c, c, c * 1.0])
    bg = np.full_like(rgb, 0.02)
    return rgb * a[..., None] + bg * (1 - a[..., None]), nrm


def preview(h, a, path):
    comp, nrm = render(h, a)
    strip = np.concatenate([(p * 255).astype(np.uint8)
                            for p in (comp, np.dstack([to_unit(h)] * 3), np.dstack([a] * 3))], 1)
    Image.fromarray(strip).resize((1536, 512), Image.LANCZOS).save(path)
    return comp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=2)
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--path", default=None)
    ap.add_argument("--no-preview", action="store_true")
    a = ap.parse_args()
    if a.path:
        with open(a.path, encoding="utf-8") as f:
            strokes = json.load(f)["strokes"]
        name = os.path.splitext(os.path.basename(a.path))[0]
    else:
        strokes = auto_strokes(a.seed)
        name = str(a.seed)
    h, al = generate(a.size, a.seed, strokes)
    Image.fromarray((to_unit(h) * 65535).astype(np.uint16)).save("height_%s.png" % name)
    Image.fromarray((np.clip(al, 0, 1) * 65535).astype(np.uint16)).save("alpha_%s.png" % name)
    print("saved height_%s.png alpha_%s.png" % (name, name))
    if not a.no_preview:
        preview(h, al, "preview.png")
        print("saved preview.png")


if __name__ == "__main__":
    main()
