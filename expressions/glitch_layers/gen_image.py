# -*- coding: utf-8 -*-
"""
gen_image.py — 横に引きずった塗り重ね（グリッチ／ピクセルソート風）の画像を生成する

  pip install numpy scipy pillow
  python gen_image.py --seed 4 --width 1536 --height 2048         # 自動レイアウト
  python gen_image.py --layers layers.json                        # レイヤーを手で指定
    → basecolor_<name>.png / preview.png

layers.json（座標は 0〜1、左上原点。上から順に塗り重ねる。rect 以外は省略可）:
  {"background": ["#1b2232", "#151a28"],
   "layers": [{"rect": [0.36, 0.05, 0.66, 0.45], "color": "#bff3dd",
               "step": 0.012, "jag": 0.03, "smear": 0.25, "smear_dir": -1,
               "dry": 0.4, "drip": 0.0, "opacity": 1.0}]}
    rect     : [左, 上, 右, 下]
    step     : 縁の段々の高さ（ブロック感）
    jag      : 縁の段々の横方向のずれ幅
    smear    : 横に引きずる長さ（画像幅に対する比）
    smear_dir: 引きずる向き（1=右, -1=左, 0=両方）
    dry      : 掠れ（横線状に抜ける）度合い 0〜1
    drip     : 下へ垂れる長さ（画像高さに対する比）
    opacity  : 不透明度

しくみ:
  1. 矩形の左右の縁を行ごとに段々にずらす（数行ずつ同じずれ量＝ブロック状の階段）
  2. 行ごとに長さの違う「引きずり」を左右に伸ばす（減衰しながら伸びる。行のバンドごとに長さが変わる）
  3. 横に伸びた細い線のノイズで掠れさせる（筆で横に払ったような細い抜け）
  4. 一部の列を下へ垂らす
  5. 一部の行バンドを横にずらす（グリッチ）
  6. 上のレイヤーから順に色を塗り重ねる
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
PALETTE = {
    "bg_top": "#1d2636", "bg_bottom": "#141a28",
    "teal": "#3f8a86", "teal_dark": "#244a52", "mint": "#86e8c8", "cream": "#f2f0d8",
    "pink": "#f06b7c", "magenta": "#9b3e72", "ink": "#121624",
}
ROW_HAIR = 0.10        # 塗り方向に流れる明暗の筋（横に長く、なめらか）
FLOW_LEN = 0.15        # 筋の長さ（画像幅に対する比）
MURA = 0.35            # 面の中のなめらかなムラ（明暗と濃さ）
MURA_SCALE = 0.35      # ムラの大きさ（画像幅に対する比）
BAND_SMOOTH = 2.0      # 引きずりの長さが行ごとに変わる境目のなめらかさ（px, 1024px 基準）
MURA_ASPECT = 0.06     # ムラの縦横比（小さいほど塗り方向＝横に伸びる）
MURA_HUE = 0.06        # ムラに混ぜる色の揺らぎ
SOFT = (0.8, 2.5)      # 塗りの縁と掠れのやわらかさ（縦, 横 px。1024px 基準）
DRY_SOFT = 2.5         # 掠れの境目のなだらかさ（大きいほどなめらか）
SHIFT_BANDS = 12       # 横ずれさせる行バンドの数（グリッチ）
SHIFT_MAX = 0.03       # 横ずれの最大量（幅に対する比）
GRAIN = 0.008          # 全体の粒子


def hex2rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)])


def band_noise(n, band_px, rng, lo=0.0, hi=1.0):
    """数行〜数十行ごとに値が変わる 1D ノイズ（バンド状）"""
    out = np.empty(n)
    y = 0
    while y < n:
        b = max(1, int(rng.exponential(band_px)))
        out[y:y + b] = rng.uniform(lo, hi)
        y += b
    return out


def streak_noise(H, W, rng, xlen, ylen=0.7):
    """横に長く伸びたノイズ（0〜1）。横方向は縮小して作ってから伸ばす（速い）"""
    k = max(1, int(xlen / 6))
    w = W // k + 2
    r = rng.normal(0, 1, (H, w))
    f = ndi.gaussian_filter(r, (ylen, xlen / k))
    f = ndi.zoom(f, (1, (W + 0.0) / w), order=1)[:, :W]
    if f.shape[1] < W:
        f = np.pad(f, ((0, 0), (0, W - f.shape[1])), mode="edge")
    f /= f.std() + 1e-9
    return 0.5 + 0.5 * np.tanh(f)


def _decay_max(m, logd):
    """out[x] = max_{x'<=x} m[x'] * d^(x-x')  を対数領域の累積最大で一度に求める（行ごとに d が違う）"""
    x = np.arange(m.shape[1])[None, :]
    with np.errstate(divide="ignore"):
        lm = np.log(np.maximum(m, 1e-12))
    acc = np.maximum.accumulate(lm - x * logd[:, None], axis=1)
    return np.exp(np.minimum(acc + x * logd[:, None], 0.0))


def drag(mask, decay_rows, direction):
    """行ごとの減衰率で、マスクを横方向に引きずる（右=1, 左=-1）"""
    logd = np.log(np.clip(decay_rows, 1e-9, 1.0))
    if direction > 0:
        return _decay_max(mask, logd)
    return _decay_max(mask[:, ::-1], logd)[:, ::-1]


def drip_down(mask, decay_cols):
    return _decay_max(mask.T, np.log(np.clip(decay_cols, 1e-9, 1.0))).T


def layer_alpha(H, W, L, rng):
    x0, y0, x1, y1 = L["rect"]
    X0, X1, Y0, Y1 = x0 * W, x1 * W, y0 * H, y1 * H
    step = max(1, int(L.get("step", 0.012) * H))
    jag = L.get("jag", 0.03) * W
    ys = np.arange(H)
    # 1. 段々の縁：step 行ごとに同じずれ量
    nsteps = H // step + 2
    jl = np.repeat(rng.normal(0, 1, nsteps), step)[:H] * jag * 0.5
    jr = np.repeat(rng.normal(0, 1, nsteps), step)[:H] * jag * 0.5
    # ときどき大きく欠ける・はみ出す
    # 縁はほぼまっすぐで、ときどき段（ノッチ）が入る
    calm = np.repeat(rng.random(nsteps) < 0.7, step)[:H]
    jl = np.where(calm, jl * 0.1, jl); jr = np.where(calm, jr * 0.1, jr)
    # 上下の縁も段々に
    stepx = max(1, int(L.get("step", 0.012) * W * 1.5))
    nx = W // stepx + 2
    jt = np.repeat(rng.normal(0, 1, nx) * (rng.random(nx) < 0.4), stepx)[:W] * step * 1.5
    jb = np.repeat(rng.normal(0, 1, nx) * (rng.random(nx) < 0.4), stepx)[:W] * step * 1.5
    xs = np.arange(W)
    inside_x = (xs[None, :] >= (X0 + jl)[:, None]) & (xs[None, :] < (X1 + jr)[:, None])
    inside_y = (ys[:, None] >= (Y0 + jt)[None, :]) & (ys[:, None] < (Y1 + jb)[None, :])
    a = (inside_x & inside_y).astype(float)
    # 2. 横の引きずり
    sm = L.get("smear", 0.2) * W
    if sm > 1:
        # 行バンドの境目をなめらかに（隣の行とのつながり）
        lens = ndi.gaussian_filter1d(band_noise(H, max(2, step * 0.7), rng, 0.0, 1.0), BAND_SMOOTH * W / 1024) ** 2 * sm + 1
        dec = np.exp(-1.0 / lens)
        dirn = L.get("smear_dir", 0)
        sn = streak_noise(H, W, rng, W * 0.1, 1.0)
        src = a * (0.6 + 0.4 * sn)
        if dirn >= 0:
            a = np.maximum(a, drag(src, dec, 1) * 0.95)
        if dirn <= 0:
            lens2 = ndi.gaussian_filter1d(band_noise(H, max(2, step * 0.7), rng, 0.0, 1.0), BAND_SMOOTH * W / 1024) ** 2 * sm + 1
            a = np.maximum(a, drag(src, np.exp(-1.0 / lens2), -1) * 0.95)
    # 3. 掠れ：横に長い細線ノイズで抜く（引きずった部分ほど抜けやすい）
    dry = L.get("dry", 0.3)
    if dry > 0:
        hair = streak_noise(H, W, rng, W * 0.06, 0.5)
        hair2 = streak_noise(H, W, rng, W * 0.035, 0.5)
        k = 0.6 * hair + 0.4 * hair2
        thr = dry * (1.15 - a)
        a = a * np.clip((k - thr * 0.8) * 6 / DRY_SOFT + 0.5 * (1 - 1 / DRY_SOFT), 0, 1)
    # 4. 垂れ：下端から、段々に細くなる柱がブロック状に垂れる
    dr = L.get("drip", 0.0) * H
    if dr > 1:
        cx0, cx1 = X0 + (X1 - X0) * rng.uniform(0.1, 0.4), X1 - (X1 - X0) * rng.uniform(0.0, 0.3)
        y = Y1
        op = 0.95
        w_start = X1 - X0
        while y < Y1 + dr and cx1 - cx0 > 2:
            hgt = rng.uniform(0.5, 2.5) * step * 2
            sl_y = slice(int(y), int(min(y + hgt, H)))
            # 段ごとに横線状の掠れ
            seg = np.zeros((H, W)); seg[sl_y, int(cx0):int(cx1)] = op
            a = np.maximum(a, seg)
            y += hgt
            wdt = cx1 - cx0
            if wdt > w_start * 0.3:       # ある程度細くなったら、その幅のまま垂れる
                cx0 += rng.uniform(-0.05, 0.25) * wdt * 0.5
                cx1 -= rng.uniform(-0.05, 0.25) * wdt * 0.5
            if rng.random() < 0.2:          # ときどき横にずれる
                sh = rng.normal(0, 0.15) * wdt
                cx0 += sh; cx1 += sh
            op *= rng.uniform(0.85, 0.97)
        # 垂れ部分にも横線の掠れ
        a = a * (0.75 + 0.25 * streak_noise(H, W, rng, W * 0.02, 0.4))
    # 5. 行バンドの横ずれ
    for _ in range(int(L.get("shift_bands", SHIFT_BANDS * 0.3))):
        yb = rng.integers(0, H); hb = int(rng.integers(2, max(3, step * 2)))
        dx = int(rng.normal(0, SHIFT_MAX * W))
        a[yb:yb + hb] = np.roll(a[yb:yb + hb], dx, axis=1)
    # 縁と掠れをやわらかく
    sc = W / 1024
    a = ndi.gaussian_filter(a, (SOFT[0] * sc, SOFT[1] * sc))
    # なめらかなムラ：濃いところ・薄いところが大きくゆるやかに変わる
    if MURA > 0:
        mu = ndi.gaussian_filter(rng.normal(0, 1, (H // 8 + 1, W // 8 + 1)), (max(MURA_SCALE * W / 8 * MURA_ASPECT, 0.5), MURA_SCALE * W / 8))
        mu = ndi.zoom(mu / (mu.std() + 1e-9), (H / mu.shape[0], W / mu.shape[1]), order=1)[:H, :W]
        a = a * np.clip(1 - MURA * 0.5 * (1 - np.tanh(mu)) * 0.8, 0, 1)
    # ぼかし（横方向に流れたやわらかい面）
    bx = L.get("blur_x", 0.0) * W
    if bx > 0.5:
        a = ndi.gaussian_filter(a, (0.6, bx))
    # 6. 上下のフェード（矩形の上端→下端で不透明度を変える）
    f0, f1 = L.get("fade", [1.0, 1.0])
    tt = np.clip((ys - Y0) / max(Y1 - Y0, 1), 0, 1)
    a = a * (f0 + (f1 - f0) * tt)[:, None]
    return np.clip(a, 0, 1) * L.get("opacity", 1.0)


def siblings(rect, color, rnd, n, tones, **kw):
    """1つの面を、少しずれた矩形の重なりに分解する（塗り重ねた面のムラ）"""
    x0, y0, x1, y1 = rect
    out = [{"rect": rect, "color": color, **kw}]
    for _ in range(n):
        w = (x1 - x0) * rnd.uniform(0.25, 0.7); h = (y1 - y0) * rnd.uniform(0.1, 0.4)
        sx = rnd.uniform(x0 - 0.02, x1 - w + 0.02); sy = rnd.uniform(y0, y1 - h)
        out.append({"rect": [sx, sy, sx + w, sy + h], "color": rnd.choice(tones),
                    **{**kw, "opacity": rnd.uniform(0.5, 0.9), "jag": kw.get("jag", 0.02) * 0.5}})
    return out


def auto_layers(seed):
    rnd = random.Random(seed)
    P = PALETTE
    cx = rnd.uniform(0.45, 0.52)      # 中央の柱の位置
    j = lambda v, r=0.02: v + rnd.uniform(-r, r)
    L = []
    # 左側：ティールの横に流れる面。上ほど明るく、下へ消えていく
    L.append({"rect": [0.0, 0.0, j(cx - 0.06), j(0.55)], "color": P["teal"], "smear": 0.12, "smear_dir": 1,
              "dry": 0.3, "step": 0.005, "jag": 0.04, "fade": [1.0, 0.0], "blur_x": 0.01})
    L.append({"rect": [0.0, 0.0, j(cx - 0.12), j(0.18)], "color": P["mint"], "smear": 0.25, "smear_dir": 1,
              "dry": 0.45, "step": 0.004, "jag": 0.06, "fade": [0.9, 0.0]})
    L.append({"rect": [0.0, j(0.22), j(cx - 0.02), j(0.85)], "color": P["teal_dark"], "smear": 0.3, "smear_dir": 1,
              "dry": 0.55, "step": 0.004, "jag": 0.08, "fade": [0.9, 0.0]})
    L.append({"rect": [j(0.1), j(0.55), j(cx), j(0.75)], "color": P["teal"], "smear": 0.35, "smear_dir": 0,
              "dry": 0.75, "step": 0.003, "jag": 0.1, "fade": [0.7, 0.0]})
    # 左の暗い横帯
    L.append({"rect": [j(0.18), j(0.215), j(cx - 0.02), j(0.30)], "color": P["ink"], "smear": 0.2, "smear_dir": -1,
              "dry": 0.45, "step": 0.006, "jag": 0.04, "opacity": 0.9})
    # 右側：暗い塊とピンク／マゼンタの引きずり（右へ流れて消える）
    L.append({"rect": [j(cx + 0.12), 0.0, 1.0, j(0.6)], "color": P["ink"], "smear": 0.08, "smear_dir": 0,
              "dry": 0.25, "step": 0.01, "jag": 0.04, "fade": [1.0, 0.3]})
    L.append({"rect": [j(cx + 0.19), j(0.14), 1.0, j(0.3)], "color": P["magenta"], "smear": 0.25, "smear_dir": 1,
              "dry": 0.45, "step": 0.006, "jag": 0.05, "opacity": 0.85})
    L.append({"rect": [j(cx + 0.17), j(0.09), j(0.82), j(0.2)], "color": P["pink"], "smear": 0.3, "smear_dir": 1,
              "dry": 0.5, "step": 0.005, "jag": 0.04, "opacity": 0.85})
    # 中央の柱：上はクリーム〜ミント、下でピンク。縁はほぼまっすぐ
    L += siblings([j(cx - 0.12), 0.0, j(cx + 0.16), j(0.46)], P["mint"], rnd, 4,
                  [P["cream"], "#a8f0d6", "#6fd3b6", P["pink"]], smear=0.008, smear_dir=0, dry=0.12, step=0.012, jag=0.015)
    L += siblings([j(cx - 0.06), 0.03, j(cx + 0.12), j(0.22)], P["cream"], rnd, 3,
                  ["#fbf8e8", "#d9f5e4", P["mint"]], smear=0.008, smear_dir=0, dry=0.25, step=0.012, jag=0.015,
                  fade=[1.0, 0.6])
    L.append({"rect": [j(cx - 0.04), j(0.36), j(cx + 0.1), j(0.47)], "color": P["pink"], "smear": 0.02, "smear_dir": 0,
              "dry": 0.2, "step": 0.014, "jag": 0.02, "opacity": 0.85})
    L.append({"rect": [j(cx + 0.2), j(0.29), j(cx + 0.31), j(0.39)], "color": P["pink"], "smear": 0.03, "smear_dir": 0,
              "dry": 0.1, "step": 0.016, "jag": 0.02})
    # 垂れ：中央下のピンクの柱
    L.append({"rect": [j(cx + 0.03), j(0.5), j(cx + 0.17), j(0.63)], "color": P["pink"], "smear": 0.06, "smear_dir": -1,
              "dry": 0.3, "step": 0.012, "jag": 0.02, "drip": 0.25, "opacity": 0.9})
    # 左の細いピンクの線
    L.append({"rect": [0.0, j(0.385, 0.01), j(cx - 0.04), j(0.395, 0.01)], "color": P["pink"], "smear": 0.15,
              "smear_dir": 0, "dry": 0.45, "step": 0.004, "jag": 0.06})
    chips = [{"area": [cx - 0.1, 0.05, cx + 0.15, 0.45], "color": P["cream"], "count": 10},
             {"area": [cx - 0.1, 0.15, cx + 0.15, 0.5], "color": P["pink"], "count": 6},
             {"area": [cx + 0.1, 0.0, cx + 0.3, 0.6], "color": P["teal"], "count": 10},
             {"area": [cx - 0.2, 0.2, cx, 0.4], "color": P["ink"], "count": 15}]
    return {"background": [P["bg_top"], P["bg_bottom"]], "layers": L, "chips": chips}


def generate(W, H, seed, spec):
    rng = np.random.default_rng(seed)
    top, bot = [hex2rgb(c) for c in spec.get("background", [PALETTE["bg_top"], PALETTE["bg_bottom"]])]
    g = np.linspace(0, 1, H)[:, None, None]
    img = top * (1 - g) + bot * g
    img = np.broadcast_to(img, (H, W, 3)).copy()
    # 背景にもうっすら横の流れ
    img *= (0.92 + 0.08 * streak_noise(H, W, rng, W * 0.05))[..., None]
    for L in spec["layers"]:
        a = layer_alpha(H, W, L, rng)
        col = hex2rgb(L["color"])
        # 行ごとの明暗（横線の質感）
        hair = 1 + ROW_HAIR * np.tanh((streak_noise(H, W, rng, W * FLOW_LEN, 1.2 * W / 1024) - 0.5) * 3)
        # 色のムラ：明るさと色味をなめらかに揺らす（横に伸びた大きな斑）
        m1 = ndi.gaussian_filter(rng.normal(0, 1, (H // 8 + 1, W // 8 + 1)), (max(MURA_SCALE * W / 8 * MURA_ASPECT, 0.5), MURA_SCALE * W / 8))
        m1 = ndi.zoom(m1 / (m1.std() + 1e-9), (H / m1.shape[0], W / m1.shape[1]), order=1)[:H, :W]
        shade = 1 + MURA * 0.35 * np.tanh(m1)
        tint = np.array([1 + MURA_HUE, 1, 1 - MURA_HUE])
        c = col[None, None, :] * shade[..., None] * hair[..., None]
        c = c * (1 + (tint - 1)[None, None, :] * np.tanh(m1)[..., None])
        c = np.clip(c, 0, 1)
        img = img * (1 - a[..., None]) + c * a[..., None]
    # 小さなブロック（グリッチのかけら）。少しにじませて浮かないようにする
    for ch in spec.get("chips", []):
        col = hex2rgb(ch["color"])
        x0, y0, x1, y1 = ch["area"]
        m = np.zeros((H, W))
        for _ in range(ch.get("count", 20)):
            w = int(rng.uniform(0.006, 0.04) * W); h = int(rng.uniform(0.002, 0.008) * H)
            x = int(rng.uniform(x0, x1) * W); y = int(rng.uniform(y0, y1) * H)
            m[y:y + h, x:x + w] = rng.uniform(0.4, 0.8)
        m = ndi.gaussian_filter(m, (0.8 * W / 1024, 3.0 * W / 1024))
        img = img * (1 - m[..., None]) + col * m[..., None]
    img += rng.normal(0, GRAIN, img.shape)
    return np.clip(img, 0, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=4)
    ap.add_argument("--width", type=int, default=1536)
    ap.add_argument("--height", type=int, default=2048)
    ap.add_argument("--layers", default=None)
    ap.add_argument("--dump", default=None, help="自動レイアウトを JSON に書き出す（手直しの出発点）")
    a = ap.parse_args()
    if a.layers:
        with open(a.layers, encoding="utf-8") as f:
            spec = json.load(f)
        name = os.path.splitext(os.path.basename(a.layers))[0]
    else:
        spec = auto_layers(a.seed)
        name = str(a.seed)
        if a.dump:
            with open(a.dump, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False, indent=1)
            print("saved", a.dump)
    img = generate(a.width, a.height, a.seed, spec)
    Image.fromarray((img * 255).astype(np.uint8)).save("basecolor_%s.png" % name)
    Image.fromarray((img * 255).astype(np.uint8)).resize((a.width // 2, a.height // 2), Image.LANCZOS).save("preview.png")
    print("saved basecolor_%s.png" % name)


if __name__ == "__main__":
    main()
