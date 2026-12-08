# -*- coding: utf-8 -*-
"""
build_sd.py — くしゃくしゃステッカーの SD グラフを作る

手順:
  1. SD の外で height を作る:  python gen_height.py --seed 5
  2. SD > Windows > Python Editor でこのファイルを開いて Run
     → height_<SEED>.png を Bitmap（リンク）で読み込み、
        normal / basecolor（Emboss で陰影）/ mask（角丸）を出力するグラフができる
  （lib/sdkit.py を読み込みます。__file__ が取れない環境では REPO_DIR を書き換えてください）

SD 側で調整するもの: 微細な紙の繊維の追加量、法線の強さ、陰影の色と光源角度、ステッカーの形。
シワの形そのものは gen_height.py 側のパラメータで変える。
"""
import os
import sys

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = r"C:\path\to\sd\expressions\crumpled_sticker"  # ← __file__ が無い場合はここを編集
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))

import sdkit
from sdkit import setp, connect, lib, atom, blend, blur, output, log, SHAPE_SQUARE, BM_ADDSUB

# ------------------------------------------------------------------
# 調整用パラメータ
# ------------------------------------------------------------------
SEED = 5                                   # gen_height.py で作った height_<SEED>.png を使う
HEIGHT_PNG = os.path.join(HERE, "height_%d.png" % SEED)
GRAPH_NAME = "crumpled_sticker"
OUTPUT_SIZE_LOG2 = 11                      # 11 = 2048px

FIBER_OPACITY = 0.02                       # SD 側で足す細かい繊維（0 で無し）
NORMAL_INTENSITY = 6.0
EMBOSS_INTENSITY = 4.0
LIGHT_ANGLE = 0.375                        # 0〜1（左上から）
BASE_COLOR = (0.91, 0.84, 0.27, 1.0)
HIGHLIGHT = (1.0, 1.0, 0.92, 1.0)
SHADOW = (0.45, 0.38, 0.05, 1.0)
STICKER_SIZE = (0.92, 0.62)                # 角丸矩形の幅・高さ（比率）
CORNER_SOFTNESS = 3.0                      # 大きいほど角が丸い


def build():
    graph = sdkit.new_graph(GRAPH_NAME, OUTPUT_SIZE_LOG2)

    h = sdkit.bitmap(HEIGHT_PNG, (0, 0))
    if h is None:
        log("先に gen_height.py で %s を作ってください" % os.path.basename(HEIGHT_PNG))
        return
    if FIBER_OPACITY > 0:
        fib = lib("gaussian_noise", "gaussian", (150, 200))
        if fib:
            setp(fib, "scale", 64)
        h = blend(fib, h, BM_ADDSUB, FIBER_OPACITY, (300, 0))
    output(h, "height", (600, -150))

    nrm = atom("normal", (450, 100))
    connect(h, nrm, "input1")
    setp(nrm, "intensity", NORMAL_INTENSITY)
    output(nrm, "normal", (600, 100))

    col = atom("uniform", (300, 300))
    setp(col, "colorswitch", True)
    setp(col, "outputcolor", BASE_COLOR)
    emb = atom("emboss", (450, 300))
    connect(col, emb, "input1")
    connect(h, emb, "inputgradient")
    setp(emb, "intensity", EMBOSS_INTENSITY)
    setp(emb, "lightangle", LIGHT_ANGLE)
    setp(emb, "highlightcolor", HIGHLIGHT)
    setp(emb, "shadowcolor", SHADOW)
    output(emb, "basecolor", (600, 300))

    sq = lib("shape", "shape", (0, 500))
    if sq:
        setp(sq, "Pattern", SHAPE_SQUARE)
        setp(sq, "Size", 1.0)
        setp(sq, "Size_xy", STICKER_SIZE)
    sqb = blur(sq, CORNER_SOFTNESS, (150, 500))
    mask = lib("histogram_scan", "histogram", (300, 500))
    if mask:
        connect(sqb, mask)
        setp(mask, "position", 0.5)
        setp(mask, "contrast", 0.9)
    output(mask or sqb, "mask", (600, 500))

    sdkit.open_in_editor(graph)
    log("done: graph '%s' created from %s" % (GRAPH_NAME, os.path.basename(HEIGHT_PNG)))


build()
