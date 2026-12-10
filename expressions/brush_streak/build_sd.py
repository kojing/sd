# -*- coding: utf-8 -*-
"""
build_sd.py — 黒地にのせた白い絵の具の筆跡の SD グラフを作る

手順:
  1. SD の外で height を作る:  python gen_height.py --seed 2（手描きなら --path strokes.json）
  2. SD > Windows > Python Editor でこのファイルを開いて Run
     → height_<NAME>.png と alpha_<NAME>.png を Bitmap（リンク）で読み込み、
        normal / basecolor（Emboss で陰影を焼き込んだ白）/ opacityを出力するグラフができる
  （lib/sdkit.py を読み込みます。__file__ が取れない環境では REPO_DIR を書き換えてください）

SD 側で調整するもの: 法線の強さ、陰影の色と光源角度。
筆跡の形・筋・かすれは gen_height.py 側のパラメータで変える。
"""
import os
import sys

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = r"C:\path\to\sd\expressions\brush_streak"  # ← __file__ が無い場合はここを編集
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))

import sdkit
from sdkit import setp, connect, lib, atom, blend, output, log, BM_ADDSUB

# ------------------------------------------------------------------
# 調整用パラメータ
# ------------------------------------------------------------------
NAME = "2"                                 # gen_height.py が出した *_<NAME>.png（seed か JSON 名）
HEIGHT_PNG = os.path.join(HERE, "height_%s.png" % NAME)
ALPHA_PNG = os.path.join(HERE, "alpha_%s.png" % NAME)
GRAPH_NAME = "brush_streak"
OUTPUT_SIZE_LOG2 = 11                      # 11 = 2048px

FIBER_OPACITY = 0.0                        # SD 側で足す細かいノイズ（0 で無し）
NORMAL_INTENSITY = 5.0
EMBOSS_INTENSITY = 4.0
LIGHT_ANGLE = 0.375                        # 0〜1（左上から）
BASE_COLOR = (0.93, 0.93, 0.93, 1.0)
HIGHLIGHT = (1.0, 1.0, 1.0, 1.0)
SHADOW = (0.35, 0.35, 0.36, 1.0)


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

    alpha = sdkit.bitmap(ALPHA_PNG, (0, 500))
    output(alpha, "opacity", (600, 500))

    sdkit.open_in_editor(graph)
    log("done: graph '%s' created from %s" % (GRAPH_NAME, os.path.basename(HEIGHT_PNG)))


build()
