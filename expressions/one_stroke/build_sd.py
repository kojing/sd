# -*- coding: utf-8 -*-
"""
build_sd.py — 一筆の塗り跡を、既存ノードだけで作る SD グラフ（Pixel Processor 不使用）

使い方:
  Windows > Python Editor でこのファイルを開いて実行（▶）
  → 新しいパッケージに、素材ごとのグラフができる。保存は Ctrl+S
  → グラフの何もない所をクリック →「Random Seed」を変えると別の一筆になる
  → 同じ場所に出るスライダーで、反りや筋の強さなどを変える
  → 色は Uniform Color ノードで変える

使うノード:
  Perlin Noise / Gradient Axial（ライブラリ）
  Transformation 2D / Levels / Blend / Directional Warp / Uniform Color / Channel Shuffle（基本ノード）

しくみ:
  筋     = Perlin Noise を Transformation 2D で縦に引き伸ばす
  輪郭   = グラデーションにノイズを Add Sub で足し、Levels で切る
  かすれ = 「絵の具の量」と「紙や布の目」を半分ずつ混ぜ、Levels で切る
  陰影   = 高さと、少しずらした高さの差（Blend の Subtract）
  反り   = 最後にまとめて Directional Warp

SD の外での画像化は simulate.py。
"""
import glob
import os
import traceback

import sd
from sd.api.sdproperty import SDPropertyCategory, SDPropertyInheritanceMethod
from sd.api.sdbasetypes import float2, float4, int2, ColorRGBA
from sd.api.sdvaluefloat import SDValueFloat
from sd.api.sdvaluefloat2 import SDValueFloat2
from sd.api.sdvaluefloat4 import SDValueFloat4
from sd.api.sdvalueint import SDValueInt
from sd.api.sdvalueint2 import SDValueInt2
from sd.api.sdvaluebool import SDValueBool
from sd.api.sdvaluestring import SDValueString
from sd.api.sdvalueenum import SDValueEnum
from sd.api.sdvaluecolorrgba import SDValueColorRGBA
from sd.api.sdtypefloat import SDTypeFloat
from sd.api.sdapplication import SDApplicationPath
from sd.api.sbs.sdsbscompgraph import SDSBSCompGraph

# ------------------------------------------------------------------ 設定
SIZE_LOG2 = 11             # 11=2048, 10=1024
ONLY = []                  # 例: ["wipe"]。空なら全部
GRADIENT_FLIP = False      # 塗りの向きが上下逆に出たら True（Gradient Axial の白黒の向き）
NOISE_LOW, NOISE_HIGH = 0.0, 1.0   # ノイズの濃淡が弱い／強いときに狭める／広げる（例 0.2, 0.8）

IN, OUT = SDPropertyCategory.Input, SDPropertyCategory.Output
COPY, ADD, SUB, MUL, ADDSUB, MAX, MIN = range(7)      # Blend のモード番号
warnings = []


def warn(msg):
    warnings.append(msg)
    print("[WARN] " + msg)


# ==================================================================
# ノードを置く道具
# ==================================================================
class Builder(object):
    def __init__(self, app, package, name):
        self.app, self.name = app, name
        self.graph = SDSBSCompGraph.sNew(package)
        self.graph.setIdentifier(name)
        self.count, self.noises = 0, 0
        self.col, self.row = 0, 0
        try:
            self.graph.setInputPropertyValueFromId("$outputsize", SDValueInt2.sNew(int2(SIZE_LOG2, SIZE_LOG2)))
        except Exception as e:
            warn("出力サイズを設定できない: %s" % e)

    # --- 配置
    def section(self, text):
        """以降のノードを次の区画（列のまとまり）に置く"""
        self.col, self.row, self.title = self.col + (5 if self.count else 0), 0, text

    def _place(self, node, text=None):
        x, y = self.col * 150.0 + (self.row % 4) * 150.0, (self.row // 4) * 150.0
        node.setPosition(float2(x, y))
        if text or self.row == 0:
            try:
                from sd.api.sdgraphobjectcomment import SDGraphObjectComment
                c = SDGraphObjectComment.sNewAsChild(node)
                c.setPosition(float2(-50.0, 62.0))
                c.setDescription(text or self.title)
            except Exception as e:
                warn("コメントを付けられない: %s" % e)
        self.row += 1
        self.count += 1
        return node

    def _set(self, node, pid, value):
        try:
            node.setInputPropertyValueFromId(pid, value)
        except Exception as e:
            ids = [p.getId() for p in node.getProperties(IN)]
            warn("%s を設定できない: %s  候補: %s" % (pid, e, ids))

    def _format(self, node):
        """16bit にする（8bit だと輪郭が階段状になる）"""
        try:
            node.setInputPropertyInheritanceMethodFromId("$format", SDPropertyInheritanceMethod.Absolute)
            node.setInputPropertyValueFromId("$format", SDValueEnum.sFromValueId("sbs::compositing::format", "16_bits_per_channel"))
        except Exception:
            self._set(node, "$format", SDValueInt.sNew(1))

    def atom(self, kind, text=None):
        node = self._place(self.graph.newNode("sbs::compositing::" + kind), text)
        self._format(node)
        return node

    def library(self, ident, text=None):
        node = self._place(self.graph.newInstanceNode(find_library(self.app, ident)), text)
        self._format(node)
        return node

    def link(self, src, dst, pin):
        outs = [p.getId() for p in src.getProperties(OUT) if p.isConnectable()]
        try:
            src.newPropertyConnectionFromId(outs[0], dst, pin)
        except Exception as e:
            ids = [p.getId() for p in dst.getProperties(IN) if p.isConnectable()]
            warn("%s につなげない: %s  候補: %s" % (pin, e, ids))

    def expose(self, node, pid, slider):
        """ノードの値をグラフのスライダーにつなぐ"""
        try:
            prop = node.getPropertyFromId(pid, IN)
            func = node.getPropertyGraph(prop) or node.newPropertyGraph(prop, "SDSBSFunctionGraph")
            get = func.newNode("sbs::function::get_float1")
            get.setInputPropertyValueFromId("__constant__", SDValueString.sNew(slider))
            func.setOutputNode(get, True)
        except Exception as e:
            warn("%s をスライダー %s につなげない: %s" % (pid, slider, e))

    def slider(self, pid, label, default, lo, hi):
        prop = self.graph.newProperty(pid, SDTypeFloat.sNew(), IN)
        self.graph.setPropertyValue(prop, SDValueFloat.sNew(default))
        for key, val in (("label", SDValueString.sNew(label)), ("min", SDValueFloat.sNew(lo)),
                         ("max", SDValueFloat.sNew(hi)), ("clamp", SDValueBool.sNew(True))):
            try:
                self.graph.setPropertyAnnotationValueFromId(prop, key, val)
            except Exception as e:
                warn("スライダー %s の %s を設定できない: %s" % (pid, key, e))

    # --- 元になる模様
    def noise(self, scale, sx=1.0, sy=1.0, text=None):
        """Perlin Noise。sx, sy は細かさの倍率（0.05 なら20倍に引き伸ばす）。毎回ちがう模様になる"""
        self.noises += 1
        k = self.noises
        n = self.library("perlin_noise", text)
        self._set(n, "scale", SDValueInt.sNew(scale))
        # 乱数はグラフの Random Seed に、ノイズごとの番号を足したもの
        try:
            n.setInputPropertyInheritanceMethodFromId("$randomseed", SDPropertyInheritanceMethod.RelativeToParent)
        except Exception as e:
            warn("Random Seed の継承を設定できない: %s" % e)
        self._set(n, "$randomseed", SDValueInt.sNew(k * 7))
        if (NOISE_LOW, NOISE_HIGH) != (0.0, 1.0):
            n = self.levels(n, NOISE_LOW, NOISE_HIGH)
        if (sx, sy) != (1.0, 1.0):
            n = self.move(n, sx, sy, (k * 0.137) % 1.0, (k * 0.311) % 1.0)
        return n

    def gradient(self, vertical, text=None):
        g = self.library("gradient_axial", text)
        a, b = ((0.5, 0.0), (0.5, 1.0)) if vertical else ((0.0, 0.5), (1.0, 0.5))
        if vertical and GRADIENT_FLIP:
            a, b = b, a
        self._set(g, "point_1", SDValueFloat2.sNew(float2(*a)))
        self._set(g, "point_2", SDValueFloat2.sNew(float2(*b)))
        return g

    def color(self, rgb_hex, text=None):
        u = self.atom("uniform", text)
        self._set(u, "colorswitch", SDValueBool.sNew(True))
        c = [int(rgb_hex[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        self._set(u, "outputcolor", SDValueColorRGBA.sNew(ColorRGBA(c[0], c[1], c[2], 1.0)))
        return u

    # --- 加工
    def move(self, src, sx=1.0, sy=1.0, ox=0.0, oy=0.0):
        t = self.atom("transformation")
        self.link(src, t, "input1")
        self._set(t, "matrix22", SDValueFloat4.sNew(float4(sx, 0.0, 0.0, sy)))
        self._set(t, "offset", SDValueFloat2.sNew(float2(ox, oy)))
        return t

    def levels(self, src, lo, hi, out_lo=0.0, out_hi=1.0, text=None):
        n = self.atom("levels", text)
        self.link(src, n, "input1")
        for pid, v, a in (("levelinlow", lo, 0.0), ("levelinhigh", hi, 1.0),
                          ("leveloutlow", out_lo, 0.0), ("levelouthigh", out_hi, 1.0)):
            self._set(n, pid, SDValueFloat4.sNew(float4(v, v, v, a)))
        return n

    def flat(self, src, value):
        """一様な明るさ。src は大きさを合わせるためだけに使う"""
        return self.levels(src, 0.0, 1.0, value, value)

    def invert(self, src):
        return self.levels(src, 0.0, 1.0, 1.0, 0.0)

    def blend(self, top, base, mode, opacity=1.0, mask=None, slider=None, text=None):
        n = self.atom("blend", text)
        self.link(top, n, "source")
        self.link(base, n, "destination")
        if mask is not None:
            self.link(mask, n, "opacity")
        self._set(n, "blendingmode", SDValueInt.sNew(mode))
        self._set(n, "opacitymult", SDValueFloat.sNew(opacity))
        if slider:
            self.expose(n, "opacitymult", slider)
        return n

    def all_of(self, *nodes):
        """全部に含まれる所（Min）"""
        r = nodes[0]
        for n in nodes[1:]:
            r = self.blend(n, r, MIN)
        return r

    def bend(self, src, map_):
        n = self.atom("directionalwarp")
        self.link(src, n, "input1")
        self.link(map_, n, "inputintensity")
        self._set(n, "warpangle", SDValueFloat.sNew(0.0))
        self._set(n, "intensityoffset", SDValueFloat.sNew(0.5))
        self._set(n, "intensity", SDValueFloat.sNew(12.0))
        self.expose(n, "intensity", "bend")
        return n

    def output(self, src, name):
        n = self._place(self.graph.newNode("sbs::compositing::output"), name)
        self.link(src, n, "inputNodeOutput")
        for key in ("identifier", "label"):
            n.setAnnotationPropertyValueFromId(key, SDValueString.sNew(name))


_library = {}


def find_library(app, ident):
    if ident in _library:
        return _library[ident]
    mgr = app.getPackageMgr()
    root = os.path.join(app.getPath(SDApplicationPath.DefaultResourcesDir), "packages")
    names = [ident, "noise_" + ident]
    files = [f for n in names for f in glob.glob(os.path.join(root, "**", n + ".sbs"), recursive=True)]
    files += glob.glob(os.path.join(root, "**", "*%s*.sbs" % ident.split("_")[0]), recursive=True)
    for f in files:
        try:
            r = mgr.loadUserPackage(f).findResourceFromUrl(ident)
        except Exception:
            r = None
        if r:
            _library[ident] = r
            return r
    raise RuntimeError("ライブラリノード %s が見つからない（%s を検索）" % (ident, root))


# ==================================================================
# 一筆の土台（3素材で共通）
# ==================================================================
X0, X1, Y0, Y1 = 0.22, 0.78, 0.10, 0.90       # 一筆の左右・始め・終わり


class Stroke(object):
    """筋・目・輪郭。どれも b（Builder）で置いたノード"""

    def __init__(self, b, tuft=0.010, wave=0.012):
        self.b = b
        b.section("筋: Perlin を縦に引き伸ばす")
        self.wide = b.noise(5, 1, 0.12)
        coarse = b.noise(22, 1, 0.018)
        fine = b.noise(64, 1.5, 0.028)
        hair = b.noise(64, 4, 0.06)
        self.coarse = coarse
        s = b.blend(fine, coarse, COPY, 0.5)
        s = b.blend(hair, s, COPY, 0.30)
        self.streak = b.levels(s, 0.30, 0.70, text="筋")
        self.thread = b.levels(b.blend(hair, fine, COPY, 0.5), 0.28, 0.72, text="細い筋")

        b.section("紙・布の目")
        t = b.blend(b.noise(64, 5, 5), b.noise(64, 8, 7), COPY, 0.5)
        self.tooth = b.levels(t, 0.30, 0.70, text="目")

        b.section("輪郭: グラデーション + ノイズ")
        gx, gy = b.gradient(False), b.gradient(True)
        across = b.noise(5, 1, 0.01)                  # 横方向にだけ変わる
        across2 = b.noise(60, 1.4, 0.01)
        tips = b.blend(b.noise(64, 3.3, 0.01), b.noise(24, 1, 0.01), MUL)     # 所々だけ長い毛先
        lean = b.noise(1, 0.45, 0.01)                 # 端の大きな傾き
        along = b.noise(4, 0.01, 1)                   # 縦方向にだけ変わる
        along2 = b.noise(7, 0.01, 1)
        along3 = b.noise(60, 0.01, 1)
        b.slider("vary", "形のばらつき", 0.065, 0.0, 0.12)

        def shake(g, *pairs):
            for n, k in pairs:
                g = b.blend(n, g, ADDSUB, 0.065, slider="vary") if k == "vary" else b.blend(n, g, ADDSUB, k)
            return g
        self.head = shake(gy, (lean, "vary"), (across, wave), (across2, tuft * 0.3), (tips, tuft * 0.4))
        self.tail = shake(gy, (b.noise(1, 0.45, 0.01), "vary"), (b.move(across, 1, 1, 0.37, 0), wave),
                          (across2, tuft * 0.5), (tips, tuft * 1.1))
        self.left = shake(gx, (b.noise(2, 0.01, 0.6), "vary"), (along, 0.010), (along3, 0.0013))
        self.right = shake(gx, (b.noise(2, 0.01, 0.6), "vary"), (along2, 0.010), (along3, 0.0013))
        self.gx, self.gy = gx, gy

    def box(self, grow=0.0, soft=0.02, edges=None, top=0.0):
        """角の丸い四角。4辺のなだらかな坂を掛け合わせて、0.5 付近で切る。(切った形, 坂) を返す"""
        b, h = self.b, soft / 2
        left, right, head, tail = edges or (self.left, self.right, self.head, self.tail)
        l = b.levels(left, X0 - grow - h, X0 - grow + h)
        r = b.levels(right, X1 + grow - h, X1 + grow + h, 1.0, 0.0)
        t = b.levels(head, Y0 - grow - top - h, Y0 - grow - top + h)
        e = b.levels(tail, Y1 + grow - h, Y1 + grow + h, 1.0, 0.0)
        slope = b.blend(b.blend(l, r, MUL), b.blend(t, e, MUL), MUL)
        k = 0.0009 / soft                              # 縁は約2px
        return b.levels(slope, 0.5 - k, 0.5 + k), slope


def cut(b, load, tooth, sharp=0.05, text=None):
    """絵の具の量 load が、目の高さ tooth を超えた所だけ残す"""
    return b.levels(b.blend(b.invert(tooth), load, COPY, 0.5), 0.5 - sharp, 0.5 + sharp, text=text)


def finish(b, color, alpha, height, light=0.5):
    """陰影 → 反り → 出力"""
    b.section("陰影: 高さと、ずらした高さの差")
    d = 0.0011
    shifted = b.move(height, 1, 1, d, d)               # 右下を見る
    up = b.levels(b.blend(height, shifted, SUB), 0.0, 0.10)
    down = b.levels(b.blend(shifted, height, SUB), 0.0, 0.10)
    b.slider("light", "陰影の強さ", light, 0.0, 1.0)
    color = b.blend(b.color("ffffff"), color, COPY, light, mask=up, slider="light")
    color = b.blend(b.color("06080c"), color, COPY, light, mask=down, slider="light")

    b.section("反り: Directional Warp")
    b.slider("bend", "反り", 12.0, 0.0, 60.0)
    curve = b.noise(2, 0.02, 0.55)
    color, alpha, height = b.bend(color, curve), b.bend(alpha, curve), b.bend(height, curve)

    b.section("出力")
    white = b.blend(b.color("ffffff"), b.color("000000"), COPY, 1.0, mask=alpha)
    rgba = b.atom("shuffle", "色 + 不透明度")
    b.link(color, rgba, "input1")
    b.link(white, rgba, "input2")
    for pid, v in (("channelred", 0), ("channelgreen", 1), ("channelblue", 2), ("channelalpha", 4)):
        b._set(rgba, pid, SDValueInt.sNew(v))
    b.output(rgba, "color")
    b.output(color, "basecolor")
    b.output(alpha, "opacity")
    b.output(b.blend(alpha, height, MUL), "height")


# ==================================================================
# 素材
# ==================================================================
def wipe(b):
    """拭い跡: 流した水色を拭い取った一筆。グレーの膜・始めの縮れ・終わりの毛羽・残った水色"""
    s = Stroke(b, tuft=0.004)
    b.section("残った水色の面")
    # 膜とは別に縁を揺らして、残る水色の幅を場所ごとに変える（膜の方がはみ出す所もある）
    apart = [b.blend(b.noise(3, *d), g, ADDSUB, 0.030) for g, d in
             ((s.left, (0.01, 0.8)), (s.right, (0.01, 0.8)), (s.head, (0.8, 0.01)), (s.tail, (0.8, 0.01)))]
    pour, _ = s.box(grow=0.022, soft=0.075, edges=apart, top=0.022)
    film, _ = s.box(soft=0.022)
    shape = b.blend(film, pour, MAX)

    b.section("終わりの毛羽")
    b.slider("comb", "終わりの毛羽", 0.42, 0.0, 0.8)
    ramp = b.levels(s.tail, Y1 - 0.13, Y1)
    bundle = b.levels(b.blend(s.thread, s.coarse, COPY, 0.45), 0.25, 0.75)
    comb = b.levels(b.blend(bundle, ramp, ADDSUB, 0.42, slider="comb"), 0.48, 0.98)
    comb = b.blend(b.levels(ramp, 0.90, 0.99), comb, MAX)

    b.section("始めの縮れ")
    b.slider("bead", "始めの縮れ", 0.9, 0.0, 1.0)
    start = b.levels(s.head, Y0, Y0 + 0.06)
    band = b.blend(b.levels(start, 0.30, 0.42), b.levels(start, 0.56, 0.74, 1.0, 0.0), MUL)
    where = b.levels(b.noise(8, 1, 0.02), 0.36, 0.54)
    grains = b.levels(b.noise(44, 1, 0.9), 0.50, 0.58)
    bead = b.blend(b.blend(grains, band, MUL), where, MUL)
    folds = b.levels(b.noise(64, 1.6, 0.35), 0.45, 0.72)
    crinkle = b.blend(b.blend(folds, b.levels(start, 0.42, 0.62, 1.0, 0.0), MUL), where, MUL)

    b.section("色: 水色 → 膜 → 縮れ")
    blue, light = b.color("769fb4", "水色"), b.color("b4cbd6", "明るい水色")
    grey = b.color("bcc3c7", "グレーの膜")
    b.slider("film", "グレーの膜の濃さ", 1.0, 0.0, 1.0)
    skin = b.levels(b.noise(3), 0.2, 0.8, 0.0, 0.18)
    flat = b.blend(light, blue, COPY, 1.0, mask=skin)
    # 膜の濃さ: 筋が濃い所ほど水色が残る。むらの広い波で、筋の出る所と出ない所を作る
    veil = b.blend(b.levels(s.wide, 0.30, 0.62), b.levels(s.streak, 0.05, 0.72), MAX, 0.80)
    veil = b.levels(veil, 0.0, 0.75, 0.22, 0.97)
    rail = b.blend(b.levels(s.left, X0, X0 + 0.05), b.levels(s.right, X1 - 0.05, X1, 1.0, 0.0), MUL)
    rail = b.levels(b.blend(s.thread, rail, ADDSUB, 0.35), 0.10, 0.75, 0.45, 1.0)      # 両脇に寄った水色
    veil = b.blend(b.blend(veil, rail, MUL), b.invert(comb), MUL)
    veil = b.blend(veil, film, MUL)
    col = b.blend(grey, flat, COPY, 1.0, mask=veil, slider="film")
    col = b.blend(light, col, COPY, 0.75, mask=b.blend(crinkle, film, MIN))
    col = b.blend(blue, col, COPY, 0.9, mask=b.blend(bead, film, MIN), slider="bead")

    b.section("高さ")
    h = b.levels(s.streak, 0.0, 1.0, 0.44, 0.50)
    h = b.blend(s.tooth, h, ADDSUB, 0.012)
    h = b.blend(crinkle, h, ADD, 0.05)
    h = b.blend(bead, h, ADD, 0.06, slider=None)
    smooth = b.levels(b.noise(24), 0.0, 1.0, 0.49, 0.52)
    h = b.blend(smooth, h, COPY, 1.0, mask=b.blend(comb, b.invert(film), MAX))
    finish(b, col, shape, h, 0.45)


def ink(kind):
    def build(b):
        s = Stroke(b, tuft=0.014 if kind == "solid" else 0.020, wave=0.007)
        body, _ = s.box(soft=0.012)
        b.section("墨の量")
        if kind == "solid":
            # 濃い: 筋のいちばん低い所だけが白く割れる
            b.slider("crack", "白い割れ筋", 0.55, 0.0, 1.0)
            gate = b.levels(s.wide, 0.32, 0.68)
            crack = b.levels(b.blend(s.coarse, s.thread, COPY, 0.40), 0.33, 0.41)
            load = b.blend(b.levels(gate, 0.0, 1.0, 0.0, 0.55), crack, MAX)
            load = b.blend(load, b.flat(s.gy, 1.0), COPY, 0.55, slider="crack")
            load = b.levels(load, 0.42, 0.80)
            load = b.blend(b.levels(s.gy, 0.62, 0.95, 0.0, 0.85), load, MAX)
            mark = cut(b, load, b.levels(s.tooth, 0, 1, 0.05, 0.85), 0.06, "墨の乗った所")
        else:
            b.slider("load", "墨の量", 0.46, 0.0, 1.0)
            full, none = b.flat(s.gy, 1.0), b.flat(s.gy, 0.0)
            load = b.blend(full, none, COPY, 0.40, slider="load")
            load = b.blend(s.streak, load, ADDSUB, 0.20)
            load = b.blend(s.thread, load, ADDSUB, 0.16)
            load = b.blend(s.wide, load, ADDSUB, 0.16)
            if kind == "flood":
                # 擦れ→べた: 筋ごとに違う所から黒く埋まる
                b.slider("turn", "埋まり始めのばらつき", 0.30, 0.0, 0.6)
                go = b.levels(s.gy, 0.15, 0.80)
                bundle = b.levels(b.blend(b.noise(9, 1, 0.02), s.coarse, COPY, 0.6), 0.25, 0.75)
                go = b.blend(bundle, go, ADDSUB, 0.30, slider="turn")
                go = b.blend(s.thread, go, ADDSUB, 0.08)
                load = b.blend(b.levels(go, 0.40, 0.58), load, MAX)
            mark = cut(b, load, s.tooth, 0.05, "墨の乗った所")
        alpha = b.blend(mark, body, MUL)
        b.section("墨の色")
        col = b.blend(b.color("33302f", "薄い墨"), b.color("100e0e", "濃い墨"), COPY, 1.0,
                      mask=b.levels(b.blend(s.wide, s.tooth, COPY, 0.5), 0.35, 0.8, 0.0, 0.6))
        finish(b, col, alpha, b.levels(s.tooth, 0, 1, 0.47, 0.50), 0.12)
    build.__doc__ = {"solid": "濃い墨: 黒い面に白い割れ筋", "dry": "擦れた墨: 紙の目に点々と乗る",
                     "flood": "擦れ→べた: 途中から黒く埋まる"}[kind]
    return build


def paint(kind, dark, bright):
    def build(b):
        s = Stroke(b, tuft=0.006 if kind == "slab" else 0.016)
        body, slope = s.box(soft=0.035)
        b.section("絵の具の量")
        full = b.flat(s.gy, 1.0)
        weave = b.blend(b.noise(64, 4, 0.8), b.noise(64, 0.8, 4), MAX)
        weave = b.levels(weave, 0.38, 0.80, text="布目")
        blot = b.blend(b.noise(14, 1, 0.45), b.noise(4, 1, 0.6), COPY, 0.45)
        blot = b.levels(b.blend(b.noise(56, 1, 0.5), blot, COPY, 0.34), 0.30, 0.70, text="まだら")
        b.slider("dry", "かすれ", {"slab": 0.25, "dry": 0.75, "scrape": 0.80}[kind], 0.0, 1.0)
        if kind == "slab":
            lack = b.blend(b.levels(s.gy, 0.55, 1.0), b.levels(blot, 0.45, 1.0), MUL)
        elif kind == "dry":
            lack = b.levels(s.gy, 0.18, 1.0)
        else:
            lack = b.levels(b.blend(b.noise(3), blot, COPY, 0.45), 0.25, 0.80)
        used = b.blend(b.invert(lack), full, COPY, 0.5, slider="dry")
        grit = b.blend(b.levels(s.streak, 0, 1, 1, 0), blot, COPY, 0.75 if kind == "dry" else 0.52)
        grit = b.blend(weave, grit, COPY, 0.22)
        grit = b.levels(grit, 0.15, 0.85, 0.03, 0.80)
        mark = cut(b, used, grit, 0.035, "絵の具の残った所")
        alpha = b.blend(mark, body, MUL)

        b.section("厚み")
        b.slider("thick", "毛筋の深さ", 0.10, 0.0, 0.3)
        h = b.levels(blot, 0, 1, 0.42, 0.50)
        h = b.blend(s.streak, h, ADDSUB, 0.10, slider="thick")
        h = b.blend(s.thread, h, ADDSUB, 0.035)
        # 縁に押し出された土手
        rim = b.blend(b.levels(slope, 0.50, 0.70), b.levels(slope, 0.80, 0.98, 1.0, 0.0), MUL)
        rim = b.blend(rim, b.levels(b.noise(9), 0.35, 0.65), MUL)
        h = b.blend(rim, h, ADD, 0.22 if kind == "slab" else 0.08)
        h = b.blend(b.levels(mark, 0, 1, 0.75, 1.0), h, MUL)

        b.section("絵の具の色")
        tone = b.levels(b.blend(s.wide, s.streak, COPY, 0.6), 0.2, 0.8)
        col = b.blend(b.color(bright, "明るい色"), b.color(dark, "暗い色"), COPY, 0.9, mask=tone)
        finish(b, col, alpha, h, 0.55)
    build.__doc__ = {"slab": "厚塗り: べったり置いた一筆。毛筋と縁の土手", "dry": "かすれ: 進むほど絵の具が切れる",
                     "scrape": "削り: 塗ってから擦り取った、まだらな一筆"}[kind]
    return build


MATERIALS = [
    ("wipe", wipe),
    ("ink_solid", ink("solid")), ("ink_dry", ink("dry")), ("ink_flood", ink("flood")),
    ("paint_slab", paint("slab", "2b4566", "55759a")),
    ("paint_dry", paint("dry", "1a2231", "3c4f68")),
    ("paint_scrape", paint("scrape", "171a24", "4a505c")),
]


def main():
    app = sd.getContext().getSDApplication()
    package = app.getPackageMgr().newUserPackage()
    graphs = []
    for name, build in MATERIALS:
        if ONLY and name not in ONLY:
            continue
        b = Builder(app, package, name)
        build(b)
        print("  %-13s ノード %3d  %s" % (name, b.count, build.__doc__.split("\n")[0]))
        graphs.append(b.graph)
    try:
        app.getQtForPythonUIMgr().openResourceInEditor(graphs[0])
    except Exception as e:
        warn("グラフを自動で開けない（Explorer からダブルクリックで開いてください）: %s" % e)
    return graphs


if __name__ == "__main__":
    try:
        GRAPHS = main()
        print("one_stroke: 完了（警告 %d 件）" % len(warnings))
    except Exception:
        print("[ERROR] 途中で止まりました。下の文をそのまま送ってください")
        print(traceback.format_exc())
        raise
