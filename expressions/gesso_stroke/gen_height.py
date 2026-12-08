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
  3. 刷毛が絵の具を押し広げる簡易シミュレーション（形を描き込むのではなく、絵の具を動かす）
       ・刷毛の底より上の絵の具はすくい取る → 古い塗りの上を通ると押しのけて盛り上がる
       ・刷毛に含んだ絵の具を低い所へ塗り残す（足りなくなると後半がかすれる）
       ・すくった分は左右（なだらかな土手）と前（曲がり角や持ち上げで塊）へ押し出す
       ・刷毛の底の凹凸がすくい跡の筋になる。最後に絵の具をわずかにだれさせる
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

# --- 刷毛と絵の具（刷毛が絵の具を押し広げる簡易シミュレーション）---
SIM_RES = 640                 # ストロークを計算する解像度（大きいほど細かいが遅い）
BRUSH_WIDTH = 0.11            # 刷毛の幅
WIDTH_VAR = 0.12              # 幅のゆらぎ
BRUSH_CONTACT = 0.35          # 刷毛が面に触れている長さ（幅に対する比）
EDGE_RAGGED = 0.08            # 刷毛の左右の端のガタつき
THICKNESS = 1.0               # 刷毛が塗り残す厚み
THICKNESS_FADE = 0.35         # 塗り進むほど薄くなる割合
BRUSH_CURVE = 0.8             # 刷毛の端ほど持ち上がる量（断面の丸み）
PAINT_LOAD = 1.3              # 刷毛に含ませる絵の具の量（足りなくなると後半がかすれる）
SCRAPE = 0.55                 # 刷毛より上の絵の具をすくい取る割合（1回の押し付けあたり）
DEPOSIT = 0.35                # 低い所へ塗り残す速さ
PUSH_SIDE = 0.55              # すくった絵の具を横へ押し出す割合（なだらかな土手）
PUSH_FRONT = 0.3              # 刷毛の前へ押し出す割合（曲がり角・持ち上げで塊になる）
BRISTLE_COUNT = 16            # 刷毛の毛のまとまり（すくい跡の筋の本数）
BRISTLE_DEPTH = 0.16          # すくい跡の深さ
SLUMP = 2.0                   # 絵の具のだれ（ぼかしの強さ、SIM_RES の px）
RIDE = 0.55                   # 古い塗りの上では、刷毛がその分だけ乗り上げる（重なりが厚くなる）
PRESSURE_VAR = 0.35           # 押し付ける力のムラ（厚みのムラ）
SQUEEZE = 0.06                # 押し付けるたびに中央の絵の具を縁へ絞り出す割合（縁の盛り上がり）

# --- 下地 ---
GROUND_AMP = 0.2              # 下地のシワの高さ
GROUND_SCALE = 26.0           # シワの細かさ
GROUND_WARP = 0.6             # シワの歪み
GROUND_BUMPS = 0.05           # なだらかな凹凸

SMOOTH = 0.6                  # 最後に掛けるぼかし（px、1024 基準）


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
# ストローク: 刷毛が絵の具を押し広げる簡易シミュレーション
# ------------------------------------------------------------------
def paint_sim(S, seed):
    """SIM_RES の解像度で、刷毛を経路に沿って押し付けていく。
    1回の押し付けごとに
      1) 刷毛の底より上にある絵の具をすくい取る（古い塗りの上を通ると、ここで押しのける）
      2) 刷毛に含んだ絵の具を、底より低い所へ塗り残す
      3) すくった分の一部を左右へ押し出し（土手）、一部を刷毛の前へ押し出す（塊）、残りは刷毛に戻る
    最後に絵の具をわずかにだれさせる。"""
    rng = np.random.default_rng(seed + 200)
    pts, tt = stroke_path(S, seed)
    pts, tt = pts[::2], tt[::2]                   # 約 1.4px おき
    k = len(pts)
    tang = np.gradient(pts, axis=0)
    tang /= np.linalg.norm(tang, axis=1, keepdims=True) + 1e-9
    tang = ndi.gaussian_filter1d(tang, 2, axis=0)
    tang /= np.linalg.norm(tang, axis=1, keepdims=True) + 1e-9

    half = BRUSH_WIDTH * S * 0.5 * (1 + (noise1d(k, 14, seed + 201) - 0.5) * 2 * WIDTH_VAR)
    level = THICKNESS * (1 - THICKNESS_FADE * tt) * (
        1 + PRESSURE_VAR * ((noise1d(k, 18, seed + 202) - 0.5) * 1.4 + (noise1d(k, 70, seed + 206) - 0.5) * 0.8))
    rag_l = 1 + (noise1d(k, 90, seed + 204) - 0.5) * 2 * EDGE_RAGGED
    rag_r = 1 + (noise1d(k, 90, seed + 205) - 0.5) * 2 * EDGE_RAGGED

    # 刷毛の毛のまとまり: 横位置 -1..1 ごとの底の凹凸（1本のストロークで固定、少しずつ入れ替わる）
    sv = np.linspace(-1.3, 1.3, 1301)
    def bristles(seed_):
        r_ = np.random.default_rng(seed_)
        b = np.zeros_like(sv)
        for _ in range(BRISTLE_COUNT):
            b += r_.uniform(-1, 1) * np.exp(-((sv - r_.uniform(-1, 1)) / r_.uniform(0.04, 0.12)) ** 2)
        return b / (np.abs(b).max() + 1e-9)
    br_a, br_b = bristles(seed + 210), bristles(seed + 211)
    swap = noise1d(k, 5, seed + 203)

    H = np.zeros((S, S))
    owner = np.full((S, S), -10 ** 9, dtype=np.int64)   # 最後にその画素を塗った押し付けの番号
    reuse = int(2.5 * half.mean() / 1.4)                # これより前の塗りを「古い塗り」とみなす
    path_len = k * 1.4
    load = PAINT_LOAD * path_len * 2 * half.mean() * THICKNESS * 0.8
    R = int(half.max() * 1.45) + 4
    for i in range(k):
        cx, cy = pts[i]
        x0, x1 = int(cx) - R, int(cx) + R + 1
        y0, y1 = int(cy) - R, int(cy) + R + 1
        if x1 <= 0 or y1 <= 0 or x0 >= S or y0 >= S:
            continue
        X0, X1, Y0, Y1 = max(x0, 0), min(x1, S), max(y0, 0), min(y1, S)
        yy, xx = np.mgrid[Y0:Y1, X0:X1].astype(float)
        dx, dy = xx - cx, yy - cy
        tx, ty = tang[i]
        u = dx * tx + dy * ty                     # 進む向き
        v = -dx * ty + dy * tx                    # 横
        hw = half[i] * np.where(v < 0, rag_l[i], rag_r[i])
        av = np.abs(v) / hw
        contact = BRUSH_CONTACT * half[i]
        # 毛先は中央が先に出て端が遅れる弓なり（重なりの前縁が直線の段にならない）
        ub = u + contact * 0.9 * np.clip(av, 0, 1.2) ** 2
        fu = np.clip(1 - (ub / contact) ** 2, 0, 1)
        fv = np.clip((1.0 - av) / 0.35, 0, 1)
        F = fu * fv                               # 刷毛が触れている重み
        if F.max() <= 0:
            continue
        bi = np.clip(((v / hw + 1.3) / 2.6 * 1300).astype(int), 0, 1300)
        br = br_a[bi] * (1 - swap[i]) + br_b[bi] * swap[i]
        sub = H[Y0:Y1, X0:X1]
        # 古い塗りの上では乗り上げる（刷毛の底 = 塗り残す厚み + 下の絵の具の一部）
        age = i - owner[Y0:Y1, X0:X1]
        old_w = np.clip((age - reuse) / reuse, 0.0, 1.0)
        ride = RIDE * ndi.uniform_filter(sub * old_w, 5)
        lev = level[i] * (1 + BRUSH_CURVE * av ** 2 + BRISTLE_DEPTH * br) + ride
        # 1) すくい取る
        ex = np.maximum(sub - lev, 0) * F * SCRAPE
        sub -= ex
        take = ex.sum()
        # 1b) 絞り出す: 中央の絵の具を刷毛の縁の内側へ寄せる（押す力が強いほど多い）
        inner = F * np.clip((0.75 - av) / 0.35, 0, 1)
        mv = sub * inner * SQUEEZE * (level[i] / THICKNESS)
        lip = np.exp(-((av - 0.97) / 0.09) ** 2) * fu
        if lip.sum() > 0 and mv.sum() > 0:
            sub -= mv
            sub += lip / lip.sum() * mv.sum()
        # 2) 塗り残す
        need = np.maximum(lev - sub, 0) * F * DEPOSIT
        tn = need.sum()
        if tn > 0 and load > 0:
            g = min(load, tn) / tn
            sub += need * g
            load -= tn * g
        # 3) 押し出す
        if take > 0:
            side = np.exp(-((av - 1.05) / 0.16) ** 2) * np.clip(1 - (ub / (contact * 1.6)) ** 2, 0, 1)
            front = np.exp(-((ub - contact * 1.15) / (contact * 0.7)) ** 2) * np.clip(1 - av, 0, 1)
            if side.sum() > 0:
                sub += side / side.sum() * take * PUSH_SIDE
            if front.sum() > 0:
                sub += front / front.sum() * take * PUSH_FRONT
            load += take * (1 - PUSH_SIDE - PUSH_FRONT)
        H[Y0:Y1, X0:X1] = sub
        ow = owner[Y0:Y1, X0:X1]
        ow[F > 0.05] = i
        if i % 400 == 399:
            H = ndi.gaussian_filter(H, SLUMP * 0.35)
    # 持ち上げた所に残りの絵の具が塊で残る
    if load > 0 and 0 <= pts[-1][0] < S and 0 <= pts[-1][1] < S:
        yy, xx = np.mgrid[0:S, 0:S]
        blob = np.exp(-((xx - pts[-1][0]) ** 2 + (yy - pts[-1][1]) ** 2) / (2 * (half[-1] * 0.5) ** 2))
        H += blob / blob.sum() * min(load, path_len * half.mean() * 0.05)
    H = ndi.gaussian_filter(H, SLUMP)
    return H


def generate(n, seed):
    S = min(SIM_RES, n)
    stroke = paint_sim(S, seed)
    if S != n:
        stroke = ndi.zoom(stroke, n / S, order=3)[:n, :n]
    stroke = np.maximum(stroke, 0)
    mask = np.clip(stroke / (THICKNESS * 0.15), 0, 1)
    # 下地はストロークの下に隠れる
    g = ground(n, seed)
    h = g * (1 - 0.92 * mask) + stroke
    h = ndi.gaussian_filter(h, SMOOTH * n / 1024)
    # 絵の具表面の細かい肌理
    h += (noise(n, 180, seed + 300) - 0.5) * 0.01 * (0.4 + mask)
    mask = ndi.gaussian_filter(mask, 1.0 * n / 1024)
    return h, mask


# ------------------------------------------------------------------
# 出力
# ------------------------------------------------------------------
def to_unit(h):
    return (h - h.min()) / (h.max() - h.min())


def shade(h, strength=1.0):
    n = h.shape[0]
    gy, gx = np.gradient(h * n / 100 * 1.1 * strength)
    nrm = np.dstack([-gx, gy, np.ones_like(h)])
    nrm /= np.linalg.norm(nrm, axis=2, keepdims=True)
    L = np.array([-0.55, 0.55, 0.63]); L /= np.linalg.norm(L)
    H = L + [0, 0, 1]; H /= np.linalg.norm(H)
    d = np.clip((nrm @ L + 0.35) / 1.35, 0, 1)      # 回り込みのある柔らかい光
    spec = np.clip(nrm @ H, 0, 1) ** 40
    # 凹みに溜まる影 (簡易 AO)
    ao = np.clip(1 - (ndi.gaussian_filter(h, 6 * n / 1024) - h) * 4.0, 0.6, 1)
    col = np.array([0.94, 0.94, 0.935]) * (0.5 + 0.55 * d[..., None]) * ao[..., None] + spec[..., None] * 0.05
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
