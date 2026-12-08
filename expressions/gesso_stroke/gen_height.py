# -*- coding: utf-8 -*-
"""
gen_height.py — ジェッソの塗り跡の height を Python で生成する（SD の外で実行）

  pip install numpy scipy pillow
  python gen_height.py --seed 3 --size 2048
    → height_3.png   (16bit グレースケール。SD の build_sd.py が読み込む)
    → mask_3.png     (ストロークの範囲。UI 素材の切り抜き・塗り分け用)
    → preview.png    (basecolor / height / normal の確認用)

しくみ:
  1. 下地: 薄く塗ったジェッソのちりめん状のシワ（尖った尾根のノイズを数段重ねて歪ませる）
  2. ストロークの経路: 斜めに進みながら輪を描いて折り返す（トロコイド）＋ゆらぎ
  3. 経路に沿って刷毛を少しずつ押し付けていく（スタンプ）。断面は
       ・中央の平らな台地（厚み）
       ・両端に押し出された土手（カーブの外側ほど高い）
       ・進行方向に沿った刷毛の筋（毛の位置は1本のストロークで固定、塗り進むほど絵の具が減って筋が強くなる）
       ・縁のガタつき
  4. 輪が自分に重なる所は、下の絵の具を巻き込んで厚くなる（古い height を一部残して上に積む）
"""
import argparse
import math

import numpy as np
from scipy import ndimage as ndi
from PIL import Image

# ------------------------------------------------------------------
# 調整用パラメータ（長さ・幅は画像サイズに対する比率）
# ------------------------------------------------------------------
# --- ストロークの経路 ---
STROKE_ANGLE = -24.0          # 進む向き（度）。負で左上 → 右下
STROKE_SPAN = 1.15            # 端から端までの長さ（画像幅に対する比、はみ出してよい）
LOOPS = 4.6                   # 輪の数
LOOP_RX = 0.09                # 輪の大きさ（進む向き）
LOOP_RY = 0.125               # 輪の大きさ（進む向きと直交。大きいほど縦長の輪）
LOOP_TILT = 0.45              # 輪の前のめり（上側ほど前へずれる）
PATH_WOBBLE = 0.012           # 経路の手ぶれ

# --- 刷毛と絵の具 ---
BRUSH_WIDTH = 0.11            # ストロークの幅
WIDTH_VAR = 0.12              # 幅のゆらぎ
THICKNESS = 1.0               # 絵の具の厚み（台地の高さ）
THICKNESS_FADE = 0.45         # 塗り進むほど薄くなる割合
EDGE_RIDGE = 0.55             # 両端の土手の高さ
EDGE_RIDGE_OUTER = 0.6        # カーブの外側の土手をどれだけ高くするか
BRISTLE_COUNT = 40            # 刷毛の毛の数（筋の本数）
BRISTLE_DEPTH = 0.05          # 筋の深さ（塗り始め）
BRISTLE_DRY = 0.14            # 塗り進むほど筋が強くなる量
EDGE_RAGGED = 0.07            # 縁のガタつき
OVERLAP_KEEP = 0.45           # 重なったとき下の絵の具を残す割合（厚く盛り上がる）

# --- 下地 ---
GROUND_AMP = 0.2              # 下地のシワの高さ
GROUND_SCALE = 26.0           # シワの細かさ
GROUND_WARP = 0.6             # シワの歪み
GROUND_BUMPS = 0.05           # なだらかな凹凸

SMOOTH = 1.1                  # 最後に掛けるぼかし（px、1024 基準）


# ------------------------------------------------------------------
# ノイズ
# ------------------------------------------------------------------
def noise(n, freq, seed, octaves=1):
    """[0,1] のなめらかなノイズ（ランダム格子をキュービック補間）"""
    rng = np.random.default_rng(seed)
    out = np.zeros((n, n))
    amp, tot = 1.0, 0.0
    for o in range(octaves):
        f = max(int(freq * 2 ** o), 2)
        g = rng.random((f + 3, f + 3))
        z = ndi.zoom(g, (n + 2 * n / f) / (f + 3), order=3)
        off = int(n / f)
        out += amp * z[off:off + n, off:off + n]
        tot += amp
        amp *= 0.5
    out /= tot
    return (out - out.min()) / (out.max() - out.min() + 1e-9)


def noise1d(length, freq, seed):
    rng = np.random.default_rng(seed)
    g = rng.random(int(freq) + 4)
    x = np.linspace(1, int(freq) + 1, length)
    i = np.minimum(np.floor(x).astype(int), int(freq))
    t = x - i
    p0, p1, p2, p3 = g[i - 1], g[i], g[i + 1], g[i + 2]
    return 0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                  + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3)


# ------------------------------------------------------------------
# 下地: ちりめん状のシワ
# ------------------------------------------------------------------
def ground(n, seed):
    h = np.zeros((n, n))
    yy, xx = np.mgrid[0:n, 0:n].astype(float)
    wx = (noise(n, 4, seed + 1, 2) - 0.5) * GROUND_WARP * n / GROUND_SCALE * 3
    wy = (noise(n, 4, seed + 2, 2) - 0.5) * GROUND_WARP * n / GROUND_SCALE * 3
    for k, (f, a) in enumerate([(GROUND_SCALE, 1.0), (GROUND_SCALE * 2.1, 0.45), (GROUND_SCALE * 0.45, 0.6)]):
        base = noise(n, f, seed + 10 + k, 2)
        base = ndi.map_coordinates(base, [np.clip(yy + wy, 0, n - 1), np.clip(xx + wx, 0, n - 1)],
                                   order=1, mode="reflect")
        ridge = (1 - np.abs(base * 2 - 1)) ** 7      # 尖った尾根
        h += a * ridge
    h = h / h.max()
    # 塗りムラ: シワが強い所と、ほぼ平らな所
    patch = np.clip((noise(n, 3, seed + 20, 2) - 0.25) * 2.2, 0.15, 1.0)
    h = h * patch * GROUND_AMP
    h += (noise(n, 5, seed + 21, 2) - 0.5) * GROUND_BUMPS
    return h


# ------------------------------------------------------------------
# ストロークの経路
# ------------------------------------------------------------------
def stroke_path(n, seed):
    rng = np.random.default_rng(seed + 100)
    m = 6000
    t = np.linspace(0, 1, m)
    th = t * LOOPS * 2 * np.pi
    adv = STROKE_SPAN * n
    rx, ry = LOOP_RX * n, LOOP_RY * n
    # トロコイド: 前に進みながら回る（rx > 1ラジアンあたりの前進量 で輪になる）
    y = ry * np.cos(th)
    x = adv * (t - 0.5) - rx * np.sin(th) + LOOP_TILT * y
    x += (noise1d(m, 9, seed + 101) - 0.5) * PATH_WOBBLE * n * 2
    y += (noise1d(m, 11, seed + 102) - 0.5) * PATH_WOBBLE * n * 2
    a = math.radians(STROKE_ANGLE)
    px = n / 2 + x * math.cos(a) - y * math.sin(a)
    py = n / 2 - (x * math.sin(a) + y * math.cos(a))   # 画像は y 下向き
    pts = np.stack([px, py], 1)
    # 弧長で等間隔に取り直す（約 0.7px おき）
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(seg)])
    step = 0.7
    ss = np.arange(0, s[-1], step)
    pts = np.stack([np.interp(ss, s, pts[:, 0]), np.interp(ss, s, pts[:, 1])], 1)
    return pts, ss / ss[-1]


# ------------------------------------------------------------------
# ストローク: 刷毛を経路に沿って押し付けていく
# ------------------------------------------------------------------
def paint_stroke(h, n, seed):
    rng = np.random.default_rng(seed + 200)
    pts, tt = stroke_path(n, seed)
    k = len(pts)
    tang = np.gradient(pts, axis=0)
    tang /= np.linalg.norm(tang, axis=1, keepdims=True) + 1e-9
    nrm = np.stack([-tang[:, 1], tang[:, 0]], 1)
    # 曲がり（符号付き）: 外側の土手を高くする
    dtan = np.gradient(tang, axis=0)
    curv = tang[:, 0] * dtan[:, 1] - tang[:, 1] * dtan[:, 0]
    curv = ndi.gaussian_filter1d(curv, 25)
    kappa = curv / 0.7                       # 1px あたりの曲率 (stamp 間隔 0.7px)
    curv = np.clip(curv / (np.abs(curv).max() + 1e-9), -1, 1)

    half = BRUSH_WIDTH * n * 0.5
    width = half * (1 + (noise1d(k, 14, seed + 201) - 0.5) * 2 * WIDTH_VAR)
    thick = THICKNESS * (1 - THICKNESS_FADE * tt) * (0.85 + 0.3 * noise1d(k, 20, seed + 202))
    # 刷毛の毛: 横方向の位置 -1..1 に固定の凹凸 (1本のストロークの間は同じ毛)
    sv = np.linspace(-1.2, 1.2, 1201)
    bristle = np.zeros_like(sv)
    for _ in range(BRISTLE_COUNT):
        c = rng.uniform(-0.95, 0.95)
        w = rng.uniform(0.02, 0.07)
        bristle += rng.uniform(-1, 1) * np.exp(-((sv - c) / w) ** 2)
    bristle /= np.abs(bristle).max() + 1e-9
    bristle2 = np.zeros_like(sv)          # 途中で毛先が入れ替わる分
    for _ in range(BRISTLE_COUNT):
        c = rng.uniform(-0.95, 0.95)
        w = rng.uniform(0.015, 0.05)
        bristle2 += rng.uniform(-1, 1) * np.exp(-((sv - c) / w) ** 2)
    bristle2 /= np.abs(bristle2).max() + 1e-9
    swap = noise1d(k, 6, seed + 203)
    rag_l = (noise1d(k, 160, seed + 204) - 0.5) * 2
    rag_r = (noise1d(k, 160, seed + 205) - 0.5) * 2

    owner = np.full((n, n), -10 ** 9, dtype=np.int64)
    base = np.zeros((n, n))
    over = np.zeros((n, n))                  # ストロークの範囲 (mask)
    REUSE = int(3 * half / 0.7)              # この stamp 数より古い所に重なったら「重なり」
    vs = np.linspace(-1.18, 1.18, int(half * 2.36 / 0.45) + 1)   # 横方向のサンプル (0.45px おき)
    us = np.array([-0.45, 0.0, 0.45])
    U, V = np.meshgrid(us, vs)
    U, V = U.ravel(), V.ravel()
    for i in range(k):
        wv = width[i]
        # 縁のガタつき: 左右の端をそれぞれ揺らす
        edge = np.where(V < 0, 1 + EDGE_RAGGED * rag_l[i], 1 + EDGE_RAGGED * rag_r[i])
        s = V / edge
        a = np.abs(s)
        px = pts[i, 0] + tang[i, 0] * U + nrm[i, 0] * V * wv
        py = pts[i, 1] + tang[i, 1] * U + nrm[i, 1] * V * wv
        ix = np.rint(px).astype(int)
        iy = np.rint(py).astype(int)
        ok = (ix >= 0) & (ix < n) & (iy >= 0) & (iy < n)
        if not ok.any():
            continue
        # 断面
        plate = thick[i] * np.sqrt(np.clip(1.0 - a ** 6, 0, 1)) * (1 - 0.1 * a ** 2)
        side = np.sign(s) * np.sign(curv[i])                # +1 = カーブの外側
        ridge_amp = EDGE_RIDGE * thick[i] * (1 + EDGE_RIDGE_OUTER * side * abs(curv[i]))
        ridge = ridge_amp * np.exp(-((a - 0.86) / 0.13) ** 2)
        drift = 0.04 * math.sin(tt[i] * 37.0) + 0.03 * (swap[i] - 0.5)
        bi = np.clip(((s + drift + 1.2) / 2.4 * 1200).astype(int), 0, 1200)
        br = bristle[bi] * (1 - swap[i]) + bristle2[bi] * swap[i]
        bdepth = (BRISTLE_DEPTH + BRISTLE_DRY * tt[i]) * thick[i]
        groove = br * bdepth * np.clip((1.0 - a) / 0.25, 0, 1)
        prof = plate + ridge + groove
        inside = a < 1.0
        # 急カーブの内側で、回転中心を越えて裏返るサンプルは捨てる (扇状の乱れ防止)
        lat = V * wv * np.sign(kappa[i])
        ok &= lat < 0.92 / max(abs(kappa[i]), 1e-6)
        ix, iy, inside, prof, ridge = ix[ok], iy[ok], inside[ok], prof[ok], ridge[ok]
        # 重なり: 少し前の自分ではなく、古い絵の具の上に来たら下を残して積む
        # 古いほど (経路上で離れているほど) 下の絵の具として扱う。段差が出ないよう連続的に
        age = i - owner[iy, ix]
        wold = np.clip((age - REUSE) / REUSE, 0.0, 1.0)
        base[iy, ix] = base[iy, ix] * (1 - wold) + h[iy, ix] * wold
        # 縁に近いほど下の絵の具をそのまま残す (重なりの縁に溝や崖ができないように)
        a_ok = np.abs(s[ok]) if np.ndim(s) else s
        edge_t = np.clip((a_ok - 0.6) / 0.4, 0.0, 1.0) ** 2
        keep = OVERLAP_KEEP + (1.0 - OVERLAP_KEEP) * edge_t
        bnew = np.where(inside, base[iy, ix] * keep + prof, h[iy, ix] + ridge * 0.6)
        h[iy, ix] = np.where(inside, bnew, np.maximum(h[iy, ix], bnew))
        owner[iy[inside], ix[inside]] = i
        over[iy[inside], ix[inside]] = 1.0
    # 細かい穴埋め (サンプルの隙間)
    over = ndi.binary_closing(over > 0.5, iterations=2).astype(float)
    return h, over


def generate(n, seed):
    h = ground(n, seed)
    h, mask = paint_stroke(h, n, seed)
    s = SMOOTH * n / 1024
    h = ndi.gaussian_filter(h, s)
    # 絵の具表面の細かい肌理
    h += (noise(n, 180, seed + 300) - 0.5) * 0.012 * (0.4 + mask)
    mask = ndi.gaussian_filter(mask, 1.2 * n / 1024)
    return h, mask


# ------------------------------------------------------------------
# 出力
# ------------------------------------------------------------------
def to_unit(h):
    return (h - h.min()) / (h.max() - h.min())


def shade(h, strength=1.0):
    n = h.shape[0]
    gy, gx = np.gradient(h * n / 100 * 2.2 * strength)
    nrm = np.dstack([-gx, gy, np.ones_like(h)])
    nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
    L = np.array([-0.55, 0.55, 0.63]); L /= np.linalg.norm(L)
    H = L + [0, 0, 1]; H /= np.linalg.norm(H)
    d = np.clip(nrm @ L, 0, 1)
    spec = np.clip(nrm @ H, 0, 1) ** 40
    # 凹みに溜まる影 (簡易 AO)
    ao = np.clip(1 - (ndi.gaussian_filter(h, 6 * n / 1024) - h) * 4.0, 0.6, 1)
    col = np.array([0.93, 0.93, 0.92]) * (0.42 + 0.62 * d[..., None]) * ao[..., None] + spec[..., None] * 0.06
    return np.clip(col, 0, 1), nrm


def preview(h, path):
    col, nrm = shade(h)
    strip = np.concatenate([(p * 255).astype(np.uint8)
                            for p in (col, np.dstack([to_unit(h)] * 3), nrm * 0.5 + 0.5)], 1)
    Image.fromarray(strip).resize((1536, 512), Image.LANCZOS).save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--out", default=None, help="height の出力 PNG（省略時 height_<seed>.png）")
    ap.add_argument("--no-preview", action="store_true")
    a = ap.parse_args()

    h, mask = generate(a.size, a.seed)
    out = a.out or "height_%d.png" % a.seed
    Image.fromarray((to_unit(h) * 65535).astype(np.uint16)).save(out)
    Image.fromarray((np.clip(mask, 0, 1) * 255).astype(np.uint8)).save(out.replace("height_", "mask_"))
    print("saved", out, "and", out.replace("height_", "mask_"))
    if not a.no_preview:
        preview(h, "preview.png")
        print("saved preview.png")


if __name__ == "__main__":
    main()
