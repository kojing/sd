# -*- coding: utf-8 -*-
"""
build_sd.py — 横に引きずった塗り重ね（グリッチ風）の SD グラフを作る

手順:
  1. SD の外で画像を作る:  python gen_image.py --seed 4（手で直すなら --layers layers_sample.json）
  2. SD > Windows > Python Editor でこのファイルを開いて Run
     → basecolor_<NAME>.png を Bitmap（リンク）で読み込み、色調整（HSL）を通して basecolor を出力する
  （lib/sdkit.py を読み込みます。__file__ が取れない環境では HERE を書き換えてください）
"""
import os
import sys

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = r"C:\path\to\sd\expressions\glitch_layers"  # ← __file__ が無い場合はここを編集
sys.path.insert(0, os.path.join(HERE, "..", "..", "lib"))

import sdkit
from sdkit import setp, connect, atom, output, log

NAME = "4"                                   # gen_image.py が出した basecolor_<NAME>.png
IMAGE_PNG = os.path.join(HERE, "basecolor_%s.png" % NAME)
GRAPH_NAME = "glitch_layers"
OUTPUT_SIZE_LOG2 = 11
HUE = 0.5                                    # 0.5 で変化なし
SATURATION = 0.5
LIGHTNESS = 0.5


def build():
    graph = sdkit.new_graph(GRAPH_NAME, OUTPUT_SIZE_LOG2)
    img = sdkit.bitmap(IMAGE_PNG, (0, 0))
    if img is None:
        log("先に gen_image.py で %s を作ってください" % os.path.basename(IMAGE_PNG))
        return
    hsl = atom("hsl", (200, 0))
    connect(img, hsl, "input1")
    setp(hsl, "hue", HUE)
    setp(hsl, "saturation", SATURATION)
    setp(hsl, "luminosity", LIGHTNESS)
    output(hsl, "basecolor", (400, 0))
    sdkit.open_in_editor(graph)
    log("done: graph '%s' created from %s" % (GRAPH_NAME, os.path.basename(IMAGE_PNG)))


build()
