# -*- coding: utf-8 -*-
"""
build_sd.py — 墨・インクの刷毛跡の「重ねる前の素材」7種を作る SD グラフ

使い方:
  Windows > Python Editor でこのファイルを開いて実行（▶）
  → 新しいパッケージに7つのグラフができる。保存は Ctrl+S
  → グラフの何もない所をクリックすると、調整スライダーが Properties に出る
  → 色は「色A」「色B」の Uniform Color ノードで変える

出力:
  color : RGBA 8bit。RGB=墨の色、A=不透明度（ストレートアルファ）。そのまま重ねられる
  mask  : グレー 16bit。不透明度だけ（色を付け直す・マスクに使うとき用）
  紙（paper）だけは mask の代わりに height

ライブラリノードは使わず、Uniform Color と Pixel Processor だけで組む。
SD の外での画像化は simulate.py。
"""
import math
import traceback

import sd
from sd.api.sdproperty import SDPropertyCategory, SDPropertyInheritanceMethod
from sd.api.sdbasetypes import float2, int2, ColorRGBA
from sd.api.sdvaluefloat import SDValueFloat
from sd.api.sdvalueint import SDValueInt
from sd.api.sdvalueint2 import SDValueInt2
from sd.api.sdvaluebool import SDValueBool
from sd.api.sdvaluestring import SDValueString
from sd.api.sdvalueenum import SDValueEnum
from sd.api.sdvaluecolorrgba import SDValueColorRGBA
from sd.api.sdtypefloat import SDTypeFloat
from sd.api.sbs.sdsbscompgraph import SDSBSCompGraph

# ------------------------------------------------------------------ 設定
SIZE_LOG2 = 11            # 書き出しサイズ 11=2048, 10=1024
ONLY = []                 # 例: ["slit", "pool"]。空なら7種すべて
U = 1024.0                # 式の中の長さの単位（テクスチャの一辺 = 1024）
RAND = 256                # 乱数テクスチャの一辺

IN, OUT = SDPropertyCategory.Input, SDPropertyCategory.Output
FN_OUT = "unique_filter_output"
F32, U16, U8 = "hdr_high_precision", "16_bits_per_channel", "8_bits_per_channel"
warnings = []


def warn(msg):
    warnings.append(msg)
    print("[WARN] " + msg)


# ==================================================================
# 式 → 関数ノード（Python の式を Pixel Processor の中のノードにする）
# ==================================================================
class E(object):
    """式の1ノード"""

    def __init__(self, kind, args=(), const=None):
        self.kind, self.args, self.const = kind, tuple(args), const

    def __add__(self, o): return op("add", self, o)
    def __radd__(self, o): return op("add", o, self)
    def __sub__(self, o): return op("sub", self, o)
    def __rsub__(self, o): return op("sub", o, self)
    def __mul__(self, o): return op("mul", self, o)
    def __rmul__(self, o): return op("mul", o, self)
    def __truediv__(self, o):
        return op("mul", self, 1.0 / o) if not isinstance(o, E) else op("div", self, o)
    def __rtruediv__(self, o): return op("div", o, self)

    def ch(self, i):
        return E("swizzle1", [self], ("int", i))

    x = property(lambda s: s.ch(0))
    y = property(lambda s: s.ch(1))
    z = property(lambda s: s.ch(2))
    w = property(lambda s: s.ch(3))


def num(v): return v if isinstance(v, E) else E("const_float1", (), ("float", float(v)))
def op(kind, a, b): return E(kind, [num(a), num(b)])
def fn(kind, a): return E(kind, [num(a)])
def sin(a): return fn("sin", a)
def sqrt(a): return fn("sqrt", a)
def floor(a): return fn("floor", a)
def vabs(a): return fn("abs", a)
def vmin(a, b): return op("min", a, b)
def vmax(a, b): return op("max", a, b)
def clamp(v, a=0.0, b=1.0): return vmin(vmax(v, a), b)
def mix(a, b, k): return num(a) + (num(b) - num(a)) * k
def fract(a): return a - floor(a)
def gauss(d): return fn("pow2", d * d * (-1.0 / math.log(2.0)))       # exp(-d*d)
def param(name): return E("get_float1", (), ("string", name))
def pos(): return E("get_float2", (), ("string", "$pos"))
def vec2(a, b): return E("vector2", [num(a), num(b)])
def vec4(a, b, c, d): return E("vector4", [vec2(a, b), vec2(c, d)])


def sample(x, y, src=0, nearest=False):
    return E("samplecol", [vec2(x, y)], ("int2", (src, 0 if nearest else 1)))


def ramp(a, b, v):
    """smoothstep。a, b は数でも式でもよい"""
    k = clamp((v - a) / (b - a))
    return k * k * (3.0 - 2.0 * k)


PINS = {
    "add": ("a", "b"), "sub": ("a", "b"), "mul": ("a", "b"), "div": ("a", "b"),
    "min": ("a", "b"), "max": ("a", "b"),
    "sin": ("a",), "sqrt": ("a",), "floor": ("a",), "abs": ("a",), "pow2": ("a",),
    "swizzle1": ("vector",), "samplecol": ("pos",),
    "vector2": ("componentsin", "componentslast"), "vector4": ("componentsin", "componentslast"),
}


def emit(func_graph, root):
    """式を関数グラフに展開する。同じ式は1つのノードを使い回す"""
    by_key, by_obj, rows = {}, {}, {}

    def visit(e):
        if id(e) in by_obj:
            return by_obj[id(e)]
        kids = [visit(a) for a in e.args]
        key = (e.kind, e.const, tuple(k[0] for k in kids))
        if key not in by_key:
            node = func_graph.newNode("sbs::function::" + e.kind)
            depth = 1 + max([k[2] for k in kids] or [0])
            rows[depth] = rows.get(depth, 0) + 1
            node.setPosition(float2(depth * 150.0, rows[depth] * 110.0))
            if e.const is not None:
                typ, v = e.const
                val = {"float": lambda: SDValueFloat.sNew(v), "int": lambda: SDValueInt.sNew(v),
                       "int2": lambda: SDValueInt2.sNew(int2(*v)),
                       "string": lambda: SDValueString.sNew(v)}[typ]()
                node.setInputPropertyValueFromId("__constant__", val)
            for pin, k in zip(PINS.get(e.kind, ()), kids):
                k[1].newPropertyConnectionFromId(FN_OUT, node, pin)
            by_key[key] = (len(by_key), node, depth)
        by_obj[id(e)] = by_key[key]
        return by_obj[id(e)]

    func_graph.setOutputNode(visit(root)[1], True)
    return len(by_key)


# ==================================================================
# ノイズ（入力0 = 乱数テクスチャ を使う）
# ==================================================================
_salt = [0]


def reset_salt():
    _salt[0] = 0


def noise4(x, y):
    """なめらかな乱数。呼ぶたびに別の模様になる。4チャンネルぶんの関数を返す"""
    _salt[0] += 1
    k = _salt[0]
    x = x + (k * 37.0) % 251 + param("seed") * (17 + k % 5)
    y = y + (k * 91.0) % 241 + param("seed") * (29 + k % 7)
    ix, iy = floor(x), floor(y)
    fx, fy = x - ix, y - iy
    fx, fy = fx * fx * (3.0 - 2.0 * fx), fy * fy * (3.0 - 2.0 * fy)

    def tap(i, j):
        return sample(fract((ix + (i + 0.5)) / RAND), fract((iy + (j + 0.5)) / RAND), 0, True)
    a, b, c, d = tap(0, 0), tap(1, 0), tap(0, 1), tap(1, 1)
    return lambda i: mix(mix(a.ch(i), b.ch(i), fx), mix(c.ch(i), d.ch(i), fx), fy)


def noise(x, y):
    return noise4(num(x), num(y))(0)


def noise1(t):
    """1次元のなめらかな乱数 0〜1（2点で済むので軽い）"""
    _salt[0] += 1
    k = _salt[0]
    t = t + (k * 37.0) % 251 + param("seed") * (17 + k % 5)
    i = floor(t)
    f = t - i
    f = f * f * (3.0 - 2.0 * f)
    row = ((k * 91) % RAND + 0.5) / RAND
    return mix(sample(fract((i + 0.5) / RAND), row, 0, True).x,
               sample(fract((i + 1.5) / RAND), row, 0, True).x, f)


def line(t):
    """1次元のなめらかな乱数 -1〜1"""
    return noise1(t) * 2.0 - 1.0


def fbm(x, y, period, octaves, gain=0.55):
    """まだら。平均0.5。オクターブごとに回転して格子っぽさを消す"""
    total, amp, norm = num(0.0), 1.0, 0.0
    for i in range(octaves):
        total = total + noise(x / period, y / period) * amp
        norm += amp
        amp *= gain
        period *= 0.47
        x, y = x * 0.8 - y * 0.6, x * 0.6 + y * 0.8
    return total / norm


def spread(v, k):
    """平均0.5のノイズのコントラストを上げる"""
    return clamp((v - 0.5) * k + 0.5)


# ==================================================================
# 共通の段
# ==================================================================
def expr_random():
    """1 乱数: 256x256 の白色ノイズ（RGBA 別々）"""
    p = pos()
    ix, iy = floor(p.x * RAND), floor(p.y * RAND)

    def h(s):
        a, b, c = fract((ix + s) * 0.1031), fract((iy + s * 1.7) * 0.1030), fract((ix + s * 2.3) * 0.0973)
        d = a * (b + 33.33) + b * (c + 33.33) + c * (a + 33.33)
        a, b, c = a + d, b + d, c + d
        return fract((a + b) * c)
    return vec4(h(1.0), h(20.0), h(47.0), h(81.0))


def axes():
    """x=筆を横切る向き、y=筆が進む向き（上→下）。きめの大きさで割った値も返す"""
    p = pos()
    x, y, s = p.x * U, p.y * U, 1.0 / param("grain")
    return x, y, x * s, y * s


def expr_grain():
    """2 筋と紙目: R=太い筋 G=細い筋 B=紙目 A=広いむら。筋はほぼまっすぐ"""
    _, _, c, a = axes()
    x, y = c, a
    c = c + line(a / 420) * 1.6 + line(a / 60) * 0.35
    coarse = noise(c / 12, a / 1100) * 0.45 + noise(c / 5.2, a / 620) * 0.55
    fine = noise(c / 2.3, a / 460) * 0.6 + noise(c / 1.25, a / 210) * 0.4
    tooth = fbm(x, y * 1.25, 3.5, 2, 0.75)
    lane = noise(c / 44, a / 1700) * 0.6 + noise(c / 95, a / 2100) * 0.4
    return vec4(spread(coarse, 1.9), spread(fine, 1.7), spread(tooth, 2.1), spread(lane, 2.2))


def grain_here():
    p = pos()
    g = sample(p.x, p.y, 1, True)
    return g.x, g.y, g.z, g.w


def box(tuft):
    """筆幅の四角。左右はまっすぐ、上下は毛先の長さで不揃い。
    side=左右の縁からの距離、ends=上下の端からの距離、t=上から下へ 0〜1"""
    x, y, c, a = axes()
    hx, hy = param("width") * (U / 2), param("height") * (U / 2)
    wob = line(a / 330) * 2.2 + line(a / 40) * 0.5
    side = vmin(x - (U / 2 - hx) + wob, (U / 2 + hx) - x - wob)

    def tip():                                               # 毛束ごとの長さ
        return (noise(c / 2.0, a / 30) * 0.45 + noise1(c / 6) * 0.35 + noise1(c / 28) * 0.45) * tuft + line(c / 150) * 4.0
    top, bottom = y - (U / 2 - hy) - tip(), (U / 2 + hy) - y - tip()
    return x, y, c, a, side, vmin(top, bottom), clamp((y - (U / 2 - hy)) / (hy * 2.0))


def print_ink(load, tooth, soft=0.09):
    """紙目の高い所からインクが乗る。load が 1 を超えると紙目まで埋まる"""
    return ramp(-soft, soft, load - tooth)


# ==================================================================
# 3 筆跡（素材ごと）  R=高さ（紙だけ） G=不透明度 B=色の混ざり A=予備
# 入力0=乱数 入力1=筋と紙目
# ==================================================================
def ink(al, tooth, lane):
    return vec4(0.0, clamp(al), clamp(0.25 + (lane - 0.5) * 0.5 + (tooth - 0.5) * 0.45), 0.0)


def shape_slit():
    """濃い刷毛: 墨をたっぷり含んだ平筆。黒い面に、毛の割れた細い白筋が走る"""
    co, fi, to, la = grain_here()
    x, y, c, a, side, ends, t = box(15.0)
    rim = ramp(110.0, 0.0, side) * 0.13                       # 縁ほど割れやすい
    rich = ramp(0.45, 1.0, t) * param("wet") * 0.22           # 終わりほど墨がたまって埋まる
    lim = 1.02 - param("slit") * 0.56 - rim + rich

    def crack(w, length):
        n = noise(c / w, a / length) * 0.72 + noise1(c / w * 0.83 + 9.0) * 0.28
        return ramp(0.0, 0.085, n - lim + (noise1(c / 80) - 0.5) * 0.24)
    s = vmax(crack(6.5, 520), crack(3.4, 330) * 0.95)
    nibble = (noise(a / 5, c / 3) - 0.5) * 0.35
    load = 1.32 - s * (1.36 + nibble) - ramp(5.0, 0.0, side) * 0.30 - ramp(0.8, 1.0, fi) * 0.10
    al = print_ink(load, to * 0.94) * ramp(-0.5, 0.7, ends) * ramp(-0.4, 0.6, side)
    return ink(al, to, la)


def shape_dry():
    """擦れ筋: ほとんど墨の残っていない刷毛。紙目の頭だけに点々と乗る"""
    co, fi, to, la = grain_here()
    x, y, c, a, side, ends, t = box(16.0)
    drop = ramp(0.05, 0.95, t) * param("fade")
    load = (0.05 + param("load") * 0.62 + (co - 0.5) * 0.36 + (fi - 0.5) * 0.62 + (la - 0.5) * 0.24 - drop * 0.34)
    load = load - ramp(45.0, 0.0, side - fi * 14.0) * 0.20
    # 両脇に寄った墨の線
    rail = gauss((side - 9.0 - noise1(a / 90) * 5.0) / (2.2 + noise1(a / 35) * 3.0)) * param("rail")
    load = load + rail * (0.45 + 0.35 * noise1(a / 50))
    al = print_ink(load, to, 0.13) * ramp(-1.0, 7.0, ends) * ramp(0.0, 3.0, side)
    return ink(al * (0.80 + 0.20 * co), to, la)


def shape_hatch():
    """密な筋: 半分乾いた刷毛。黒と白の細い筋がせめぎ合い、端は毛羽立つ"""
    co, fi, to, la = grain_here()
    x, y, c, a, side, ends, t = box(46.0)
    strand = noise(c / 7.5, a / 380) * 0.40 + noise(c / 3.3, a / 260) * 0.36 + noise(c / 1.7, a / 170) * 0.24
    load = 0.60 + (strand - 0.5) * 3.3 + (la - 0.5) * 0.85 + (param("load") - 0.5) * 1.3
    load = load - ramp(0.55, 1.0, t) * param("fade") * 0.55 - ramp(12.0, 0.0, side) * 0.25
    al = print_ink(load, to * 0.62 + 0.19, 0.11)
    al = al * ramp(-1.0, 6.0 + fi * 20.0, ends) * ramp(-0.4, 0.8, side)
    return ink(al, to, la)


def shape_flood():
    """擦れ→べた: 乾いた筆に途中から墨が出て、筋ごとに違う所で黒く埋まる"""
    co, fi, to, la = grain_here()
    x, y, c, a, side, ends, t = box(18.0)
    start = noise1(c / 62) * 0.55 + noise1(c / 21) * 0.28 + noise1(c / 6) * 0.17
    gate = t - param("turn") - (start - 0.5) * param("spread")
    wet = ramp(-0.13, 0.07, gate + (fi - 0.5) * 0.09 + (co - 0.5) * 0.06)
    dry = 0.06 + param("load") * 0.62 + (co - 0.5) * 0.26 + (fi - 0.5) * 0.50 + (la - 0.5) * 0.15
    rail = gauss((side - 8.0) / 3.4) * ramp(-0.55, 0.0, gate) * 0.75 * param("rail")
    load = mix(dry, 1.34, wet) + rail
    crack = ramp(0.80, 0.90, noise(c / 4.2, a / 300) + ramp(70.0, 0.0, side) * 0.13)
    load = load - crack * 1.1 * wet
    al = print_ink(load, to * 0.95, 0.11) * ramp(-0.5, 2.5, ends) * ramp(-0.3, 0.9, side)
    return ink(al * mix(0.88, 1.0, wet), to, la)


def shape_pool():
    """墨だまり: 筋の先で止まった墨。先は丸く、上へ向かって擦れて消える"""
    co, fi, to, la = grain_here()
    x, y, c, a = axes()
    hx, hy = param("width") * (U / 2), param("height") * (U / 2)
    x = x + line(a / 160) * 1.2 + (noise(x / 7, y / 7) - 0.5) * 1.8 + (noise(x / 3, y / 3) - 0.5) * 0.8
    yy = y + (noise(x / 6, y / 6) - 0.5) * 3.2
    u = (x - (U / 2 - hx)) / (hx * 2.0)
    base = U / 2 + hy + (u - 0.5) * param("slant") * 520.0
    best = num(-9.0)
    for cell, rmin, rmax, k, often in ((66.0, 7.0, 31.0, 11.0, 0.66), (31.0, 2.4, 12.0, 71.0, 0.55), (17.0, 1.0, 3.4, 139.0, 0.32)):
        gx = x / cell
        ix = floor(gx)
        for i in (-1, 0, 1):
            r = sample(fract((ix + (i + 0.5 + k) + param("seed") * 13) / RAND), (k + 0.5) / RAND, 0, True)
            q = sample(fract((ix + (i + 0.5 + k) + param("seed") * 13) / RAND), (k + 8.5) / RAND, 0, True)
            cx = (ix + (i + 0.5) + (r.x - 0.5) * 0.7) * cell
            rad = rmin + (rmax - rmin) * r.y * r.y
            up = (base - hy * 0.55 * r.z) - yy                               # 先端から上へ測った距離
            dx = vabs(x - cx)
            neck = rad * (0.84 + 0.16 * gauss((up - rad) / (rad * 1.3 + 1.0)))   # 先だけ少しふくらむ
            under = vmax(rad - up, 0.0)
            shape = ramp(-0.7, 0.7, neck - sqrt(dx * dx + under * under))
            long = hy * (0.35 + 1.15 * q.x)
            body = 1.36 - ramp(0.15, 1.0, up / long) * 1.75
            inside = vmin(ramp(0.0, 0.02, cx - (U / 2 - hx)), ramp(0.0, 0.02, (U / 2 + hx) - cx))
            on = ramp(0.0, 0.01, param("amount") * often * 1.6 - r.w) * inside
            best = vmax(best, (shape * on - 1.0) * 9.0 + body)
    load = best + (fi - 0.5) * 0.35 * ramp(1.3, 0.8, best) + (co - 0.5) * 0.25 * ramp(1.3, 0.8, best)
    return ink(print_ink(load, to * 0.95, 0.10), to, la)


def shape_speck():
    """飛沫: ぽつんと落ちた粒。一部は細い尾を引く"""
    co, fi, to, la = grain_here()
    x, y, c, a = axes()
    x, y = x + (noise(x / 5, y / 5) - 0.5) * 2.4, y + (noise(x / 5 + 40.0, y / 5) - 0.5) * 2.4
    best = num(-50.0)
    for cell, size, k in ((170.0, 9.0, 11.0), (64.0, 3.0, 53.0)):
        gx, gy = x / cell, y / cell
        ix, iy = floor(gx), floor(gy)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                r = sample(fract((ix + (i + 0.5 + k) + param("seed") * 13) / RAND),
                           fract((iy + (j + 0.5 + k) + param("seed") * 7) / RAND), 0, True)
                mx, my = (ix + (i + 0.5) + (r.x - 0.5) * 0.7) * cell, (iy + (j + 0.5) + (r.y - 0.5) * 0.7) * cell
                dx, dy = x - mx, y - my
                rad = size * param("drop") * (0.3 + r.z * r.z * 0.9)
                gone = 60.0 * ramp(0.0, 0.01, r.w - param("amount") * 0.6)
                tail = 0.9 - vabs(dx + dy * 0.35) - ramp(0.0, 1.0, vabs(dy + rad * 2.2) - rad * 2.4) * 9.0 \
                    - ramp(0.49, 0.50, 1.0 - r.x * r.y) * 9.0
                best = vmax(best, vmax(rad - sqrt(dx * dx + dy * dy), tail) - gone)
    return ink(ramp(-0.5, 0.6, best), to, la)


def shape_paper():
    """紙: 水彩紙の細かい凹凸。不透明"""
    co, fi, to, la = grain_here()
    _, _, x, y = axes()
    bump = fbm(x, y * 1.15, 17.0, 4, 0.62)
    cloud = fbm(x, y, 420, 3)
    h = 0.4 + (bump - 0.5) * 0.42 * param("thick")
    return vec4(h, 1.0, clamp(0.5 + (cloud - 0.5) * 2.0), 0.0)


# ==================================================================
# 4 色   入力0=筆跡 入力1=色A 入力2=色B
# ==================================================================
def expr_color():
    p = pos()
    s = sample(p.x, p.y, 0, True)
    a, b = sample(0.5, 0.5, 1, True), sample(0.5, 0.5, 2, True)
    return vec4(*([mix(a.ch(i), b.ch(i), s.z) for i in range(3)] + [clamp(s.y)]))


def expr_paper_color():
    """紙だけは凹凸の陰影を付ける（光は左上から）"""
    p, px = pos(), 1.5 / 2 ** SIZE_LOG2
    s = sample(p.x, p.y, 0, True)
    lit = (sample(p.x + px, p.y + px).x - sample(p.x - px, p.y - px).x) * param("light")
    a, b = sample(0.5, 0.5, 1, True), sample(0.5, 0.5, 2, True)
    return vec4(*([clamp(mix(a.ch(i), b.ch(i), s.z) + lit * 0.42) for i in range(3)] + [1.0]))


def expr_mask():
    p = pos()
    return clamp(sample(p.x, p.y, 0, True).y)


def expr_height():
    p = pos()
    return clamp(sample(p.x, p.y, 0, True).x)


# ==================================================================
# 素材の一覧
# ==================================================================
COMMON = {
    "seed":   ("形（シード）",              1, 0, 50, 1.0),
    "grain":  ("筋と紙目の大きさ",          1, 0.4, 3, 0.01),
    "width":  ("筆の幅",                    0.6, 0.05, 0.94, 0.01),
    "height": ("筆跡の長さ",                0.84, 0.05, 0.94, 0.01),
    "slit":   ("白い割れ筋の多さ",          0.5, 0, 1, 0.01),
    "wet":    ("終わりの墨だまり",          0.5, 0, 1, 0.01),
    "load":   ("墨の量",                    0.45, 0, 1, 0.01),
    "fade":   ("終わりのかすれ",            0.4, 0, 1, 0.01),
    "rail":   ("両脇の墨の線",              0.5, 0, 1, 0.01),
    "turn":   ("黒く埋まり始める位置",      0.45, 0, 1, 0.01),
    "spread": ("埋まり始めのばらつき",      0.7, 0, 1.5, 0.01),
    "slant":  ("先端の並びの傾き",          -0.3, -1, 1, 0.01),
    "amount": ("数の多さ",                  0.6, 0, 1, 0.01),
    "drop":   ("粒の大きさ",                1, 0.3, 3, 0.01),
    "thick":  ("凹凸の強さ",                1, 0, 2, 0.01),
    "light":  ("陰影の強さ",                1, 0, 2, 0.01),
}
BOX = ["width", "height"]


def rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)) + (1.0,)


INK = ("12100f", "2b2827")
#   ID, 表示名, 式, 個別スライダー, 初期値の上書き, 色A, 色B
MATERIALS = [
    ("slit",  "濃い刷毛",   shape_slit,  BOX + ["slit", "wet"], {}) + INK,
    ("hatch", "密な筋",     shape_hatch, BOX + ["load", "fade"], dict(load=0.55)) + INK,
    ("dry",   "擦れ筋",     shape_dry,   BOX + ["load", "fade", "rail"], dict(rail=0.0, load=0.36, grain=0.8)) + INK,
    ("flood", "擦れ→べた", shape_flood, BOX + ["load", "turn", "spread", "rail"], dict(load=0.28, grain=0.8)) + INK,
    ("pool",  "墨だまり",   shape_pool,  BOX + ["slant", "amount"], dict(height=0.55)) + INK,
    ("speck", "飛沫",       shape_speck, ["amount", "drop"], dict(amount=0.3)) + INK,
    ("paper", "紙",         shape_paper, ["thick", "light"], {}, "e6e6e6", "f5f5f4"),
]


def material_params(m):
    out = []
    for pid in ["seed", "grain"] + m[3]:
        label, default, lo, hi, step = COMMON[pid]
        out.append((pid, label, float(m[4].get(pid, default)), float(lo), float(hi), step))
    return out


# ==================================================================
# Substance グラフ側
# ==================================================================
def set_absolute(node, pid, value):
    node.setInputPropertyInheritanceMethodFromId(pid, SDPropertyInheritanceMethod.Absolute)
    node.setInputPropertyValueFromId(pid, value)


def connect(src, dst, index=0, pin=None):
    """index 番目の入力につなぐ（Pixel Processor の2本目以降は input:1, input:2 …）"""
    outs = [p.getId() for p in src.getProperties(OUT) if p.isConnectable()]
    ins = [p.getId() for p in dst.getProperties(IN) if p.isConnectable()]
    want = pin or ("input" if index == 0 else "input:%d" % index)
    if want not in ins:
        if index < len(ins):
            want = ins[index]
        else:
            raise RuntimeError("入力ピン %s が見つからない。候補: %s" % (want, ins))
    src.newPropertyConnectionFromId(FN_OUT if FN_OUT in outs else outs[0], dst, want)


def note(node, text):
    try:
        from sd.api.sdgraphobjectcomment import SDGraphObjectComment
        c = SDGraphObjectComment.sNewAsChild(node)
        c.setPosition(float2(-60.0, 70.0))
        c.setDescription(text)
    except Exception as e:
        warn("コメントを付けられない: %s" % e)


def fix_size(node, log2, fmt):
    set_absolute(node, "$outputsize", SDValueInt2.sNew(int2(log2, log2)))
    set_absolute(node, "$format", SDValueEnum.sFromValueId("sbs::compositing::format", fmt))


def pixel_processor(graph, title, expr, xy, log2, fmt, srcs=(), color=True):
    node = graph.newNode("sbs::compositing::pixelprocessor")
    node.setPosition(float2(float(xy[0]), float(xy[1])))
    node.setInputPropertyValueFromId("colorswitch", SDValueBool.sNew(color))
    fix_size(node, log2, fmt)
    for i, s in enumerate(srcs):
        connect(s, node, i)
    ids = [p.getId() for p in node.getProperties(IN)]
    hit = [i for w in ("perpixel", "pixel") for i in ids if not i.startswith("$") and w in i.lower()]
    if not hit:
        raise RuntimeError("Pixel Processor の関数パラメータが見つからない。候補: %s" % ids)
    prop = node.getPropertyFromId(hit[0], IN)
    func = node.getPropertyGraph(prop) or node.newPropertyGraph(prop, "SDSBSFunctionGraph")
    count = emit(func, expr)
    note(node, title)
    print("    %-20s 関数ノード %d" % (title, count))
    return node


def uniform(graph, title, color, xy):
    node = graph.newNode("sbs::compositing::uniform")
    node.setPosition(float2(float(xy[0]), float(xy[1])))
    node.setInputPropertyValueFromId("colorswitch", SDValueBool.sNew(True))
    node.setInputPropertyValueFromId("outputcolor", SDValueColorRGBA.sNew(ColorRGBA(*color)))
    fix_size(node, 4, U8)
    note(node, title)
    return node


def add_params(graph, params):
    for pid, label, default, lo, hi, step in params:
        prop = graph.newProperty(pid, SDTypeFloat.sNew(), IN)
        graph.setPropertyValue(prop, SDValueFloat.sNew(default))
        for key, val in (("label", SDValueString.sNew(label)),
                         ("min", SDValueFloat.sNew(lo)), ("max", SDValueFloat.sNew(hi)),
                         ("step", SDValueFloat.sNew(step)), ("clamp", SDValueBool.sNew(True))):
            try:
                graph.setPropertyAnnotationValueFromId(prop, key, val)
            except Exception as e:
                warn("パラメータ %s の %s を設定できない: %s" % (pid, key, e))


def add_output(graph, src, name, xy):
    node = graph.newNode("sbs::compositing::output")
    node.setPosition(float2(float(xy[0]), float(xy[1])))
    connect(src, node, 0, "inputNodeOutput")
    for key in ("identifier", "label"):
        node.setAnnotationPropertyValueFromId(key, SDValueString.sNew(name))


def build_material(package, m):
    name, label, shape, _, _, col_a, col_b = m
    print("  %s（%s）" % (name, label))
    graph = SDSBSCompGraph.sNew(package)
    graph.setIdentifier(name)
    add_params(graph, material_params(m))
    reset_salt()
    s = 240.0
    rnd = pixel_processor(graph, "1 乱数", expr_random(), (0, 0), int(math.log(RAND, 2) + 0.5), F32)
    grain = pixel_processor(graph, "2 筋と紙目", expr_grain(), (s, 0), SIZE_LOG2, F32, [rnd])
    form = pixel_processor(graph, "3 筆跡", shape(), (s * 2, 0), SIZE_LOG2, F32, [rnd, grain])
    ca = uniform(graph, "色A", rgb(col_a), (s * 2, 240))
    cb = uniform(graph, "色B", rgb(col_b), (s * 2, 420))
    paper = name == "paper"
    col = pixel_processor(graph, "4 色", expr_paper_color() if paper else expr_color(),
                          (s * 3, 0), SIZE_LOG2, U8, [form, ca, cb])
    sub = pixel_processor(graph, "5 高さ書き出し" if paper else "5 マスク書き出し",
                          expr_height() if paper else expr_mask(),
                          (s * 3, -240), SIZE_LOG2, U16, [form], color=False)
    add_output(graph, col, "color", (s * 4, 0))
    add_output(graph, sub, "height" if paper else "mask", (s * 4, -240))
    return graph


def build():
    app = sd.getContext().getSDApplication()
    package = app.getPackageMgr().newUserPackage()
    print("ink_strokes: ノードを作成中…")
    graphs = [build_material(package, m) for m in MATERIALS if not ONLY or m[0] in ONLY]
    try:
        app.getQtForPythonUIMgr().openResourceInEditor(graphs[0])
    except Exception as e:
        warn("グラフを自動で開けない（Explorer からダブルクリックで開いてください）: %s" % e)
    return graphs


if __name__ == "__main__":
    try:
        GRAPHS = build()
        print("ink_strokes: 完了（警告 %d 件）" % len(warnings))
    except Exception:
        print("[ERROR] 途中で止まりました。下の文をそのまま送ってください")
        print(traceback.format_exc())
        raise
