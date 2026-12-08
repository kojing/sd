# -*- coding: utf-8 -*-
"""
build_sd.py
Substance Designer 用：くしゃくしゃのステッカー（シワ）グラフを自動生成するスクリプト

使い方:
  Substance Designer > Windows > Python Editor にこのファイルを開いて Run。
  （lib/sdkit.py を読み込みます。__file__ が取れない環境では REPO_DIR を書き換えてください）
  新しいパッケージに "crumpled_sticker" グラフが作られます（保存は手動で）。

構成:
  1. 折れ線3段     : Shape(Thorn) を細長くして回転・配置（主役4／枝14／細かいシワ40）
                     → 0.5グレー上に Add / Subtract で尾根と谷
  2. ギザギザ＋曲げ : 高周波Perlin の Warp → 低周波Perlin の Warp
  3. 柔らかい膨らみ : Perlin Noise → Blur → Add Sub
  4. 紙の繊維       : Gaussian Noise → Add Sub（微量）
  出力: height / normal / basecolor(Embossで陰影焼き込み) / mask(角丸矩形)

※ Tile Sampler の代わりに、折れ線を Python 側で乱数配置しています（SEEDで再現可）。
※ パラメータIDはバージョンで違う場合があるため、合わない項目は警告を出してスキップします。
   Python Editor のコンソールに出る [WARN] を見て調整してください。
"""

import os
import sys
import random

try:
    REPO_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
except NameError:
    REPO_DIR = r"C:\path\to\sd"  # ← Python Editor で __file__ が無い場合はここを編集
sys.path.insert(0, os.path.join(REPO_DIR, "lib"))

import sdkit
from sdkit import (setp, connect, lib, atom, blend, blur, output, log,
                   SHAPE_SQUARE, SHAPE_THORN, BM_ADD, BM_SUB, BM_ADDSUB)

# ------------------------------------------------------------------
# 調整用パラメータ
# ------------------------------------------------------------------
SEED = 7
GRAPH_NAME = "crumpled_sticker"
OUTPUT_SIZE_LOG2 = 11          # 11 = 2048px

# 折れ線の3段構成: (本数, 長さ範囲, 幅範囲, 強さ範囲)
#   幅は Thorn 形状の Size_xy x。Thorn は中心が尖り外側へなめらかに消えるので折れ目に向く
CREASE_TIERS = [
    (4,  (0.70, 1.00), (0.12, 0.27), (0.25, 0.50)),   # 主役の長い折れ
    (14, (0.16, 0.40), (0.05, 0.12), (0.10, 0.22)),   # 枝分かれ
    (40, (0.04, 0.14), (0.02, 0.04), (0.03, 0.09)),   # 細かいシワ
]
VALLEY_RATIO = 0.4             # 谷（凹）になる割合

JITTER_SCALE = 18              # 折れ線をギザギザにする高周波ノイズ
JITTER_INTENSITY = 0.15
WARP_SCALE = 2.5               # 折れ線を大きく曲げる低周波ノイズ
WARP_INTENSITY = 0.8
LOWFREQ_OPACITY = 0.2          # 柔らかい膨らみ
FIBER_OPACITY = 0.015          # 紙の繊維（入れすぎるとザラザラ）

NORMAL_INTENSITY = 4.0
EMBOSS_INTENSITY = 3.0
BASE_COLOR = (0.91, 0.83, 0.24, 1.0)   # 黄色

# ------------------------------------------------------------------
# メイン
# ------------------------------------------------------------------
def build():
    random.seed(SEED)
    graph = sdkit.new_graph(GRAPH_NAME, OUTPUT_SIZE_LOG2)

    X = 0
    # --- 1. 折れ線（3段） ------------------------------------------
    acc = atom("uniform", (X, -400))
    setp(acc, "colorswitch", False)
    setp(acc, "outputcolor", (0.5, 0.5, 0.5, 1.0))

    row = 0
    for count, length, width, strength in CREASE_TIERS:
        for i in range(count):
            x = X + 150 + (row // 20) * 500
            y = -400 + (row % 20) * 140
            row += 1
            s = lib("shape", "shape", (x, y))
            if s is None:
                break
            setp(s, "Pattern", SHAPE_THORN)
            setp(s, "Size", 1.0)
            setp(s, "Size_xy", (random.uniform(*width), random.uniform(*length)))
            setp(s, "Angle", random.random())
            t = atom("transformation", (x + 150, y))
            connect(s, t, "input1")
            setp(t, "offset", (random.uniform(-0.5, 0.5), random.uniform(-0.5, 0.5)))
            mode = BM_SUB if random.random() < VALLEY_RATIO else BM_ADD
            acc = blend(t, acc, mode, random.uniform(*strength), (x + 300, y))

    # --- 2. ギザギザ → 大きな曲げ ---------------------------------
    X = 150 + (row // 20 + 1) * 500
    jn = lib("perlin_noise", "perlin", (X, 400))
    if jn:
        setp(jn, "scale", JITTER_SCALE)
    j = atom("warp", (X + 150, 200))
    connect(acc, j, "input1")
    connect(jn, j, "inputgradient")
    setp(j, "intensity", JITTER_INTENSITY)

    wn = lib("perlin_noise", "perlin", (X + 150, 400))
    if wn:
        setp(wn, "scale", WARP_SCALE)
    w = atom("warp", (X + 300, 200))
    connect(j, w, "input1")
    connect(wn, w, "inputgradient")
    setp(w, "intensity", WARP_INTENSITY)
    h = blur(w, 0.3, (X + 450, 200))

    # --- 3. 柔らかい膨らみ -----------------------------------------
    X += 600
    low = lib("perlin_noise", "perlin", (X, -200))
    if low:
        setp(low, "scale", 2)
        setp(low, "disorder", random.random())
    low = blur(low, 4.0, (X + 150, -200))
    h = blend(low, h, BM_ADDSUB, LOWFREQ_OPACITY, (X + 300, 200))

    # --- 4. 紙の繊維 -----------------------------------------------
    fib = lib("gaussian_noise", "gaussian", (X + 300, 600))
    if fib:
        setp(fib, "scale", 64)
    h = blend(fib, h, BM_ADDSUB, FIBER_OPACITY, (X + 600, 200))

    X += 900
    # --- 出力 ------------------------------------------------------
    output(h, "height", (X + 300, 0))

    nrm = atom("normal", (X, 200))
    connect(h, nrm, "input1")
    setp(nrm, "intensity", NORMAL_INTENSITY)
    output(nrm, "normal", (X + 300, 200))

    col = atom("uniform", (X - 150, 450))
    setp(col, "colorswitch", True)
    setp(col, "outputcolor", BASE_COLOR)
    emb = atom("emboss", (X, 450))
    connect(col, emb, "input1")
    connect(h, emb, "inputgradient")
    setp(emb, "intensity", EMBOSS_INTENSITY)
    setp(emb, "lightangle", 0.375)          # 左上から
    setp(emb, "highlightcolor", (1.0, 1.0, 0.95, 1.0))
    setp(emb, "shadowcolor", (0.35, 0.28, 0.0, 1.0))
    output(emb, "basecolor", (X + 300, 450))

    # 角丸矩形マスク
    sq = lib("shape", "shape", (X - 300, 700))
    if sq:
        setp(sq, "Pattern", SHAPE_SQUARE)
        setp(sq, "Size", 1.0)
        setp(sq, "Size_xy", (0.94, 0.64))
    sqb = blur(sq, 3.0, (X - 150, 700))
    mask = lib("histogram_scan", "histogram", (X, 700))
    if mask:
        connect(sqb, mask)
        setp(mask, "position", 0.5)
        setp(mask, "contrast", 0.9)
    output(mask or sqb, "mask", (X + 300, 700))

    sdkit.open_in_editor(graph)
    log("done: graph '%s' created." % GRAPH_NAME)


build()
