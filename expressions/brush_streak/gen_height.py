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

BRISTLE = 0.16                  # 毛の溝の深さ（平均）
GROOVE_SPACING_PX = 2.6         # 溝の間隔（px, 1024px 基準）
CREAM = 1.0                     # なめらかな太い畝の強さ
BRISTLE_FINE = 0.006            # 表面の細かいざらつき
EDGE_RIDGE = 0.25               # 縁の土手
EDGE_DRY = 0.5                 # 縁のかすれやすさ（0〜1）
SPLAY = 0.15                    # かすれた所で筋が広がる量
WOBBLE = 0.06                   # 幅の揺らぎ
LUMP = 0.15                      # 厚みのムラ
SMOOTH = 0.6                    # 厚い所で筋がならされる度合い（0〜1）
CAP_LEN = 0.7                   # 描き始めの丸みの奥行き（1 で半円）
TIP_WIDTH = 0.45                # 描き始めの筆先の幅（本体に対する比）
TIP_LEN = 1.6                   # 筆先から本体の幅になるまでの長さ（ブラシ幅の半分×倍率）
ROLL_LEN = 5.0                  # 塗りだまり（縁のロール）の長さ（同上）
TONGUE = 0.25                   # 縁から横に張り出す塗りの舌の大きさ
OVERLAP_KEEP = 0.3              # 重なったとき下の厚みを残す割合
THIN_ALPHA = 0.45               # この厚み以下は半透明になる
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
# 1本のストロークの表面（進行位置 t × 横位置 v のテーブル）
# ------------------------------------------------------------------
TT, VV, VR = 768, 2048, 1.6     # テーブルの解像度と v の範囲（-VR〜VR）


def stroke_tables(rs, W_px, L_px):
    """G: 表面の凹凸（毛の溝＋溝の間の盛り上がり＋なめらかな太い畝）
       K: かすれたときに残る度合い（束になって残る）"""
    rng = np.random.default_rng(rs)
    tg = np.linspace(0, 1, TT)[:, None]
    vg = np.linspace(-VR, VR, VV)[None, :]
    dv = 2 * VR / (VV - 1)
    G = np.zeros((TT, VV))
    # 毛の溝：本数は幅に比例。深さは対数正規（ほとんど浅く、ときどき深い）
    count = int(2 * W_px / GROOVE_SPACING_PX)
    for _ in range(count):
        v0 = rng.uniform(-1.05, 1.05)
        d = BRISTLE * min(rng.lognormal(-0.3, 0.6), 4.0)
        w = rng.uniform(0.6, 2.2) / W_px                      # 溝の幅（v 単位）。細く鋭く
        t0 = 0.0 if rng.random() < 0.6 else rng.uniform(0, 0.6)
        t1 = 1.0 if rng.random() < 0.6 else rng.uniform(min(t0 + 0.15, 1), 1)
        slope = rng.normal(0, 0.02)
        wav_a = rng.uniform(0, 0.01); wav_f = rng.uniform(2, 6); wav_p = rng.uniform(0, 6.3)
        vc = v0 + slope * (tg - 0.5) + wav_a * np.sin(tg * wav_f * 6.283 + wav_p)   # (TT,1)
        env = smoothstep(t0, t0 + 0.04, tg) * (1 - smoothstep(t1 - 0.04, t1, tg))
        lo = int((v0 - 0.06 - w * 3 + VR) / dv); hi = int((v0 + 0.06 + w * 3 + VR) / dv) + 1
        lo, hi = max(lo, 0), min(hi, VV)
        x = (vg[:, lo:hi] - vc) / w
        ax = np.abs(x)
        prof = -np.clip(1 - ax, 0, 1) ** 1.2 + 0.12 * np.exp(-((ax - 1.8) / 0.8) ** 2)   # 溝＋両脇のわずかな盛り上がり
        G[:, lo:hi] += d * prof * env
    # 細かい表面のざらつき（進行方向に伸びる）
    G += BRISTLE_FINE * ndi.gaussian_filter(rng.normal(0, 1, (TT, VV)), (TT / 60, 0.8)) * 3
    # なめらかな帯：厚い絵の具で溝が埋まり、太い畝になる
    ln = ndi.gaussian_filter(rng.normal(0, 1, (TT, VV)), (TT / 8, VV / 20))
    lane = smoothstep(-0.3, 0.9, ln / (ln.std() + 1e-9))
    G *= 1 - SMOOTH * lane
    ridges = np.zeros((TT, VV))
    for _ in range(rng.integers(2, 5)):
        v0 = rng.uniform(-0.7, 0.7); w = rng.uniform(0.08, 0.25)
        a = rng.uniform(0.25, 0.6) * CREAM
        t0 = rng.uniform(0, 0.4); t1 = rng.uniform(t0 + 0.25, 1.0)
        env = smoothstep(t0, t0 + 0.1, tg) * (1 - smoothstep(t1 - 0.15, t1, tg))
        vc = v0 + rng.normal(0, 0.03) * (tg - 0.5) * 4
        ridges += a * np.exp(-((vg - vc) / w) ** 2) * env
    rn = ridges / (ridges.max() + 1e-9)
    G *= 1 - 0.9 * smoothstep(0.15, 0.6, rn)          # 畝の上は溝が埋まる
    G += ridges * (0.5 + 0.5 * lane)
    # かすれの残り方：数px〜十数px の束＋溝の盛り上がり
    bund = ndi.gaussian_filter1d(rng.normal(0, 1, VV), 11 / W_px / dv)
    bund = bund / (np.abs(bund).max() + 1e-9)
    bund2 = ndi.gaussian_filter1d(rng.normal(0, 1, VV), 1.5 / W_px / dv)
    bund2 /= np.abs(bund2).max() + 1e-9
    K = (0.7 * bund + 0.3 * bund2)[None, :] * 0.5 + 0.5
    # 進行方向に伸びた抜け（擦れて下地が見える所）
    blot = ndi.gaussian_filter(rng.normal(0, 1, (TT, VV)), (TT / 25, 8 / W_px / dv))
    K = K * 0.75 + 0.25 * (blot / (blot.std() + 1e-9) * 0.25 + 0.5)
    # 一様分布にならす：かすれ度合い x のとき、ちょうど x の割合が抜ける
    r = np.empty(K.size); r[np.argsort(K, axis=None)] = np.linspace(0, 1, K.size)
    return G, r.reshape(K.shape)


def sample_table(T, ti, vi):
    return ndi.map_coordinates(T, [ti.ravel(), vi.ravel()], order=1, mode="nearest").reshape(ti.shape)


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
        # 描き始めは筆先が細い所から広がる
        s_all = np.arange(m) * step
        wob = wob * (TIP_WIDTH + (1 - TIP_WIDTH) * smoothstep(0, W * TIP_LEN, s_all))
        # 縁の張り出し（ところどころ片側に舌のように出る）
        rr = np.random.default_rng(rs + 9)
        tongue_p = np.zeros(m); tongue_m = np.zeros(m)
        for _ in range(rr.integers(1, 4)):
            c = rr.uniform(0.15, 0.85) * m; wdt = rr.uniform(0.03, 0.08) * m
            prof_t = np.exp(-((np.arange(m) - c) / wdt) ** 2) * rr.uniform(0.5, 1.0) * TONGUE
            (tongue_p if rr.random() < 0.5 else tongue_m)[:] += prof_t
        # 塗りだまり：片側の縁に押し出された絵の具のロール（縁から少しはみ出す）
        blob_side = st.get("blob_side", 1 if si % 2 else -1)
        roll_env = blob * smoothstep(W * 0.1, W * 0.6, s_all) * (1 - smoothstep(W * 1.5, W * ROLL_LEN, s_all))
        roll_env *= 1 + 0.25 * noise1d(m, m / (W * 0.8) + 1, rs + 15)
        if blob_side > 0:
            tongue_p += roll_env * 0.18
        else:
            tongue_m += roll_env * 0.18
        capn = noise1d(256, 6, rs + 11)
        G, K = stroke_tables(rs + 20, W / step, m)
        rip = noise1d(512, 40, rs + 14)
        edge_n = noise1d(m, m / (W * 0.5) + 1, rs + 16)                 # 縁のかすれ具合の揺らぎ                                  # ロールのしわ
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
            # 最近点の番号は画素単位で飛ぶので、進行方向のずれ u で補って連続な位置にする
            kc = np.clip(k + u / step, 0, m - 1)
            ar = np.arange(m)
            at = lambda arr: np.interp(kc, ar, arr)
            t = kc / (m - 1)
            # かすれ度合い（0=たっぷり, 1=完全にかすれ）
            dry_s = (1 - smoothstep(0, dry_in, t)) if dry_in > 0.005 else np.zeros_like(t)
            dry = np.maximum(dry_s, smoothstep(1 - dry_out, 1, t))
            # かすれた所は筋が扇状に広がる
            vraw = (-dx * D[k, 1] + dy * D[k, 0]) / W
            ext = np.where(vraw > 0, 1 + at(tongue_p), 1 + at(tongue_m))
            wk = at(wob)
            vw = vraw / (wk * ext)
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
            ti = t * (TT - 1)
            vi = (vb + at(flow) + VR) / (2 * VR) * (VV - 1)
            # 縁ほどかすれやすい
            # 縁ほどかすれやすい（絵の具が多い描き始めほど縁はきれい）
            edge_k = EDGE_DRY * (0.3 + 0.7 * smoothstep(0.1, 0.5, t))
            dry_e = np.clip(dry + edge_k * smoothstep(0.7 + 0.15 * at(edge_n), 1.05, av), 0, 1.2)
            keep = sample_table(K, ti, vi)
            # 縁とかすれの境目は 1px ほどでなめらかに（ジャギー防止）
            wgt = np.clip((1 + SPLAY * dry - av_w) * W * wk / 1.2, 0, 1)
            wgt *= np.clip((keep - dry_e) * 25, 0, 1)
            cov &= wgt > 0
            if not cov.any():
                continue
            surf = sample_table(G, ti, vi)
            amount = load * (1 - 0.4 * t) * (1 - dry_e * 0.85)
            prof = np.clip(1 - np.minimum(av, 1) ** 2.5, 0, 1) ** 0.35
            ridge = EDGE_RIDGE * np.exp(-((av - 0.9) / 0.08) ** 2) * (1 - dry_e)
            lump = 1 + LUMP * (lumpmap[y0:y1, x0:x1] - 0.5) * 2
            # 塗りだまり：縁に沿ったロール。ロールに沿ったしわ（進行方向に伸びる）が入る
            bl = 0
            if blob > 0:
                vc = blob_side * 0.78
                across = np.exp(-((v - vc) / 0.22) ** 2)
                wr = rip[((v + 1.5) / 3 * 511).clip(0, 511).astype(int)]
                bl = at(roll_env) * across * (1.2 + 0.35 * wr) * 1.3
            val = np.maximum(amount * (prof * lump + surf) + ridge + bl, 0.02)
            # かすれて絵の具が薄い所は半透明（擦れたグレー）
            al = np.clip((amount * (1 + 0.5 * surf) - 0.04) / THIN_ALPHA, 0, 1)
            sl = (slice(y0, y1), slice(x0, x1))
            hw = h[sl]; aw = alpha[sl]
            # 同じストローク内は高い方を採り、別ストロークの上では下の厚みを一部残して乗る
            ow = owner[sl]
            same = ow == si
            newh = np.where(same, np.maximum(val, hw), val + hw * OVERLAP_KEEP * aw)
            wc = wgt[cov]
            hw[cov] = hw[cov] * (1 - wc) + newh[cov] * wc
            aw[cov] = np.maximum(aw[cov], al[cov] * wc)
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
    h = ndi.gaussian_filter(h, 0.5 * n / 1024)
    a = ndi.gaussian_filter(a, 0.6 * n / 1024)
    thin = 1 - np.clip(h / (THIN_ALPHA * 2), 0, 1)
    h = h + WEAVE * weave(n) * thin * a
    return h, a


def to_unit(h):
    return (h - h.min()) / (h.max() - h.min() + 1e-9)


def render(h, a, light=(-0.3, -0.45, 0.84), strength=1.2):
    n = h.shape[0]
    gy, gx = np.gradient(h * n / 100 * strength)
    nrm = np.dstack([-gx, -gy, np.ones_like(h)])
    nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
    L = np.array(light, float); L /= np.linalg.norm(L)
    Hv = L + [0, 0, 1]; Hv /= np.linalg.norm(Hv)
    d = np.clip(nrm @ L, 0, 1) / L[2]
    spec = np.clip(nrm @ Hv, 0, 1) ** 40
    ao = np.clip(1 - (ndi.gaussian_filter(h, 2 * n / 1024) - h) * 2.0, 0.45, 1)
    c = np.clip((0.58 + 0.4 * d) * ao + spec * 0.15, 0, 1)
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
