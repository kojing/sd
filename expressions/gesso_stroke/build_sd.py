# -*- coding: utf-8 -*-
"""
build_sd.py — ジェッソの塗り跡の SD グラフを作る

手順:
  1. SD の外で height と mask を作る:  python gen_height.py --seed 3
  2. SD > Windows > Python Editor でこのファイルを開いて Run
     → height_<SEED>.png / mask_<SEED>.png を Bitmap（リンク）で読み込み、
        height / normal / ao / basecolor（Emboss で陰影 × AO）/ mask を出力するグラフができる
  （lib/sdkit.py を読み込みます。__file__ が取れない環境では HERE を書き換えてください）

SD 側で調整するもの: 微細な肌理の追加量、法線の強さ、陰影の色と光源角度、凹みの影の濃さ。
ストロークの形・断面・下地のシワは gen_height.py 側のパラメータで変える。
"""
import os
import sys

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = r"C:\path\to\sd\expressions\gesso_stroke"  # ← __file__ が無い場合はここを編集
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))

import sdkit
from sdkit import setp, connect, lib, atom, blend, output, log, BM_ADDSUB, BM_MUL

# ------------------------------------------------------------------
# 調整用パラメータ
# ------------------------------------------------------------------
SEED = 3                                   # gen_height.py で作った height_<SEED>.png を使う
HEIGHT_PNG = os.path.join(HERE, "height_%d.png" % SEED)
MASK_PNG = os.path.join(HERE, "mask_%d.png" % SEED)
GRAPH_NAME = "gesso_stroke"
OUTPUT_SIZE_LOG2 = 11                      # 11 = 2048px

GRAIN_OPACITY = 0.015                      # SD 側で足す細かい肌理（0 で無し）
NORMAL_INTENSITY = 5.0
EMBOSS_INTENSITY = 3.0
LIGHT_ANGLE = 0.375                        # 0〜1（左上から）
BASE_COLOR = (0.93, 0.93, 0.915, 1.0)      # ジェッソの白（わずかに温かい）
HIGHLIGHT = (1.0, 1.0, 1.0, 1.0)
SHADOW = (0.55, 0.56, 0.58, 1.0)           # 影はほんの少し青み
AO_HEIGHT_DEPTH = 0.12                     # 凹みの影の深さ（HBAO の Height Depth）
AO_RADIUS = 0.08
AO_OPACITY = 0.55                          # basecolor に掛ける AO の強さ（0 で無し）


def build():
    graph = sdkit.new_graph(GRAPH_NAME, OUTPUT_SIZE_LOG2)

    h = sdkit.bitmap(HEIGHT_PNG, (0, 0))
    if h is None:
        log("先に gen_height.py で %s を作ってください" % os.path.basename(HEIGHT_PNG))
        return
    if GRAIN_OPACITY > 0:
        grain = lib("gaussian_noise", "gaussian", (150, 200))
        if grain:
            setp(grain, "scale", 96)
        h = blend(grain, h, BM_ADDSUB, GRAIN_OPACITY, (300, 0))
    output(h, "height", (750, -200))

    nrm = atom("normal", (450, 100))
    connect(h, nrm, "input1")
    setp(nrm, "intensity", NORMAL_INTENSITY)
    output(nrm, "normal", (750, 100))

    # 凹み（輪の内側の隙間、重なりの縁、下地のシワの谷）に溜まる影
    ao = lib("ambient_occlusion_hbao", "ambient_occlusion", (450, 450))
    if ao:
        connect(h, ao)
        setp(ao, "height_depth", AO_HEIGHT_DEPTH)
        setp(ao, "radius", AO_RADIUS)
        output(ao, "ambientocclusion", (750, 450))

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
    base = emb
    if ao and AO_OPACITY > 0:
        gray2col = atom("gradient", (600, 450))   # グレースケール AO をカラーに
        connect(ao, gray2col, "input1")
        base = blend(gray2col, emb, BM_MUL, AO_OPACITY, (600, 300))
    output(base, "basecolor", (750, 300))

    m = sdkit.bitmap(MASK_PNG, (0, 650))
    if m is not None:
        output(m, "mask", (750, 650))
    else:
        log("mask は読み込めませんでした（%s）" % os.path.basename(MASK_PNG))

    sdkit.open_in_editor(graph)
    log("done: graph '%s' created from %s" % (GRAPH_NAME, os.path.basename(HEIGHT_PNG)))


build()
