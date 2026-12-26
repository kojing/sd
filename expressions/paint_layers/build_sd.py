# -*- coding: utf-8 -*-
"""
build_sd.py — 重ね塗り抽象画の「重ねる前の素材」8種を作る SD グラフ

使い方:
  Windows > Python Editor でこのファイルを開いて実行（▶）
  → 新しいパッケージに8つのグラフができる。保存は Ctrl+S
  → グラフの何もない所をクリックすると、調整スライダーが Properties に出る
  → 色は「色A」「色B」の Uniform Color ノードで変える

どのグラフも出力は2つ:
  color  : RGBA 8bit。RGB=色と陰影、A=不透明度（ストレートアルファ）。そのまま重ねられる
  height : グレー 16bit。厚み（法線や質感を別に作りたいとき用）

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
ONLY = []                 # 例: ["slab", "scrape"]。空なら8種すべて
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
    """x, y と、筋の向きに沿った座標 a（進む向き）・c（横切る向き）。dir 0=縦筋 1=横筋"""
    p = pos()
    x, y, d = p.x * U, p.y * U, param("dir")
    return x, y, mix(y, x, d), mix(x, y, d)


def expr_grain():
    """2 筋・布目・まだら: R=太い筋 G=細い筋 B=キャンバスの布目 A=まだら"""
    x, y, a, c = axes()
    s = 1.0 / param("grain")
    x, y, a, c = x * s, y * s, a * s, c * s
    c = c + line(a / 210) * 3.0 + (noise(a / 130, c / 60) - 0.5) * 7.0
    coarse = (noise(c / 34, a / 520) * 0.26 + noise(c / 13, a / 300) * 0.30
              + noise(c / 5.5, a / 170) * 0.26 + noise(c / 2.6, a / 80) * 0.18)
    fine = noise(c / 2.9, a / 140) * 0.40 + noise(c / 1.5, a / 70) * 0.36 + noise(c / 1.1, a / 14) * 0.24
    # 布目: 縦糸と横糸が交互に上に来る。糸の太さと位置を少し乱す
    per = 4.6
    wx, wy = x + (noise(x / 8, y / 40) - 0.5) * 5.0, y + (noise(x / 40, y / 8) - 0.5) * 5.0
    over = sin(wx * (math.pi / per)) * sin(wy * (math.pi / per))
    tx = 0.5 + 0.5 * sin(wx * (2 * math.pi / per) + 1.57)
    ty = 0.5 + 0.5 * sin(wy * (2 * math.pi / per) + 1.57)
    weave = vmax(tx * (0.62 + 0.38 * over), ty * (0.62 - 0.38 * over)) * (0.45 + 1.1 * noise(x / 3.2, y / 3.2))
    return vec4(spread(coarse, 2.3), spread(fine, 1.9), clamp(weave), spread(fbm(x, y, 95, 6), 2.6))


def patch(rough, end_rag, streak, start=0.3):
    """四角い塗りの、縁からの距離（内側が正）。縁は手描きらしく揺らす"""
    x, y, a, c = axes()
    d = param("dir")
    hx, hy = param("width") * (U / 2), param("height") * (U / 2)

    def wob(t):
        nick = ramp(0.72, 0.95, noise1(t / 23)) * line(t / 6) * 5.0      # 所々だけ欠ける
        return (line(t / 260) * 6.0 + line(t / 70) * 2.6 + line(t / 14) * 0.7 + line(t / 4) * 0.35 + nick) * rough
    rag = (streak - 0.55) * end_rag
    top_rag, side_rag = rag * (1.0 - d), rag * d
    left = x - (U / 2 - hx) + wob(y) + side_rag * start      # 描き始めは整い、描き終わりが割れる
    right = (U / 2 + hx) - x + wob(y) + side_rag
    top = y - (U / 2 - hy) + wob(x) + top_rag * start
    bottom = (U / 2 + hy) - y + wob(x) + top_rag
    lr, tb = vmin(left, right), vmin(top, bottom)
    r = 7.0                                                  # 角の丸み
    k = vmax(r - vabs(lr - tb), 0.0) / r
    dist = vmin(lr, tb) - k * k * r * 0.25
    along = mix((y - (U / 2 - hy)) / (hy * 2.0), (x - (U / 2 - hx)) / (hx * 2.0), d)
    return x, y, a, c, dist, clamp(along)


def lip(dist, t, at, width):
    """縁に押し出された絵の具の土手。所々で強くなる"""
    k = ramp(0.35, 0.8, noise1(t / 120)) * 0.8 + 0.2
    return gauss((dist - at) / width) * k * (0.75 + 0.5 * noise1(t / 13))


# ==================================================================
# 3 形と厚み（素材ごと）  R=厚み G=不透明度 B=色の混ざり A=つや
# 入力0=乱数 入力1=筋・布目・まだら
# ==================================================================
def grain_here():
    p = pos()
    g = sample(p.x, p.y, 1, True)
    return g.x, g.y, g.z, g.w


def shape_slab():
    """厚塗り面: 平筆でべったり置いた四角。縁の土手・毛筋・筋沿いのしわ"""
    co, fi, we, bl = grain_here()
    x, y, a, c, d, t = patch(param("rough"), 5.0, co)
    grit = co * 0.42 + fi * 0.16 + we * 0.16 + bl * 0.26
    zone = ramp(0.42, 0.72, fbm(x, y, 260, 3)) * 0.55 + ramp(0.55, 1.0, t) * 0.55
    load = 1.12 - param("dry") * (0.25 + zone)
    cover = ramp(-0.05, 0.06, load - grit)
    edge = ramp(-0.8, 1.2, d - ramp(0.6, 1.0, grit) * 3.0 * param("rough"))
    thin = 1.0 - param("dry") * clamp(zone * 1.5 + (co - 0.5) * 0.8) * 0.85     # 薄くなって下が透ける
    al = cover * edge * clamp(thin)
    # しわ: 筋に沿って絵の具が寄った細い段差。長さも出る場所もまばら
    f = c / 150 + (noise(c / 120, a / 160) - 0.5) * 0.22 + line(a / 45) * 0.012
    q = fract(f) - 0.5
    crease = gauss(q * 150 / 1.7) * ramp(0.55, 0.85, noise(floor(f) * 3.7, a / 110))
    step = clamp(q * 150 / 4.0 + 0.5) * gauss(vmax(q, 0.0) * 7.0) * ramp(0.5, 0.85, noise(floor(f) * 5.3, a / 150))
    body = 0.34 + (co - 0.5) * 0.17 + (fi - 0.5) * 0.10 + (bl - 0.5) * 0.10
    h = al * (body + (crease * 0.24 + step * 0.09 + lip(d, x + y, 4.5, 3.2) * 0.42) * param("thick"))
    tone = (noise(c / 90, a / 420) - 0.5) * 1.3 + (co - 0.5) * 0.45 + (bl - 0.5) * 0.5 + 0.5
    return vec4(h + we * 0.035 * (1.0 - al * 0.6), al, clamp(tone), 0.6)


def shape_drybrush():
    """かすれ筋: 絵の具の少ない筆を引いた跡。筋に割れて布目を拾う"""
    co, fi, we, bl = grain_here()
    x, y, a, c, d, t = patch(param("rough") * 1.3, 130.0, co, 0.07)
    grit = co * 0.50 + fi * 0.18 + we * 0.20 + bl * 0.12
    lane = noise(c / 60, a / 700)
    load = 1.02 - param("dry") * (0.22 + ramp(0.15, 1.0, t) * 0.55 + (0.5 - lane) * 0.55)
    cover = ramp(-0.07, 0.09, load - grit)
    edge = ramp(0.0, 1.0, (d - co * 9.0) / (3.0 + ramp(0.3, 1.0, fi) * 10.0))
    al = cover * edge * (0.86 + 0.14 * fi)
    h = al * (0.18 + (co - 0.5) * 0.17 + (fi - 0.5) * 0.12 + lip(d, a, 5.0, 3.0) * 0.12 * param("thick"))
    tone = 0.5 + (lane - 0.5) * 1.4 + (co - 0.5) * 0.7 + (bl - 0.5) * 0.3
    return vec4(h + we * 0.05, al, clamp(tone), 0.25)


def shape_scrape():
    """削り・剥がれ: 塗ってから擦り取った跡。まだらに欠けて粒が残る"""
    co, fi, we, bl = grain_here()
    x, y, a, c, d, t = patch(param("rough") * 1.6, 60.0, co)
    big = spread(fbm(x + 300.0, y, 210, 4), 2.4)
    pit = spread(fbm(x, y, 11, 4), 2.8)
    grit = bl * 0.24 + pit * 0.24 + co * 0.22 + we * 0.11 + fi * 0.19
    load = 1.0 - param("dry") * (0.28 + big * 0.62) - ramp(60.0, 0.0, d) * 0.22
    cover = ramp(-0.035, 0.05, load - grit)
    al = cover * ramp(-1.0, 2.0, d - pit * 14.0 * param("rough"))
    halo = ramp(-0.16, 0.10, load - grit) * ramp(0.0, 40.0, d) * 0.28     # 擦れて残った薄い膜
    al = vmax(al, halo * (0.4 + 0.6 * we))
    h = cover * al * (0.20 + (bl - 0.5) * 0.12 + (fi - 0.5) * 0.08 + (pit - 0.5) * 0.10) * param("thick")
    tone = 0.45 + (big - 0.5) * 0.9 + (co - 0.5) * 0.5
    return vec4(h + we * 0.06, al, clamp(tone), 0.3)


def shape_glaze():
    """薄塗り: 水でのばした半透明の膜。片側へ消えていく"""
    co, fi, we, bl = grain_here()
    x, y, a, c, d, t = patch(param("rough"), 90.0, co, 0.15)
    cloud = spread(fbm(x, y, 240, 4), 2.0)
    soft = ramp(0.0, 1.0, (d - bl * 22.0) / (8.0 + cloud * 90.0))
    fade = 1.0 - param("dry") * ramp(0.1, 1.0, t + (cloud - 0.5) * 0.5 + (co - 0.5) * 0.25)
    al = soft * fade * (0.42 + cloud * 0.30 + (co - 0.5) * 0.42 + (we - 0.5) * 0.16 + (fi - 0.5) * 0.16)
    rim = gauss((d - bl * 22.0 - 5.0) / 4.0) * 0.16 * fade              # 乾いた縁にたまった色
    h = al * 0.05 + we * 0.07 + (fi - 0.5) * 0.02
    return vec4(h, clamp(al + rim), clamp(0.5 + (cloud - 0.5) * 1.1 + (co - 0.5) * 0.6), 0.1)


def shape_impasto():
    """厚盛り: ナイフで置いた分厚い絵の具。大きなうねりとめくれた縁"""
    co, fi, we, bl = grain_here()
    x, y, a, c, d, t = patch(param("rough") * 1.5, 4.0, co)
    wa = a + (fbm(x, y, 200, 2) - 0.5) * 90.0 + line(c / 190) * 14.0
    f = wa / 74
    q = fract(f)
    amp = ramp(0.35, 0.80, noise(floor(f) * 4.1, c / 200))
    amp2 = ramp(0.35, 0.80, noise(floor(f) * 4.1 + 60.0, c / 60))
    wave = ramp(0.0, 0.62, q) * ramp(1.0, 0.66, q) * (amp * 0.7 + amp * amp2 * 0.5)   # 片側がやや急なうねり
    swell = fbm(x, y, 150, 3, 0.45)
    drag = noise(c / 7, wa / 190) * 0.6 + noise(c / 3.2, wa / 90) * 0.4
    al = ramp(-0.6, 1.2, d) * ramp(-0.04, 0.05, 1.16 - param("dry") * (0.35 + bl * 0.5) - (co * 0.5 + bl * 0.3 + we * 0.2))
    h = al * (0.40 + ((swell - 0.5) * 0.55 + wave * 0.15 + (drag - 0.5) * 0.07 + (fi - 0.5) * 0.03
                      + lip(d, x + y, 6.0, 4.5) * 0.34 + lip(d, x - y, 17.0, 8.0) * 0.14) * param("thick"))
    tone = 0.5 + (swell - 0.5) * 1.0 + (co - 0.5) * 0.35
    return vec4(h + we * 0.02 * (1.0 - al), al, clamp(tone), 0.9)


def shape_ridge():
    """稜線: ナイフの縁が残した細い線。盛り上がった線と、途切れた汚れの線を混ぜる"""
    co, fi, we, bl = grain_here()
    x, y, a, c = axes()
    half = param("height") * (U / 2)
    ends = ramp(0.0, 70.0, half - vabs(a - U / 2) + line(a / 40) * 12.0)
    off = c - U / 2 + line(a / 260) * 7.0 + line(a / 60) * 1.8 + line(a / 9) * 0.6
    w = param("line") * (0.55 + 0.9 * noise1(a / 70))
    on = ramp(0.30, 0.62, noise1(a / 150) + 0.12)
    clean = ramp(1.0, 0.45, vabs(off) / w) * on * ends
    wide = w * (0.6 + 4.5 * ramp(0.62, 0.95, noise1(a / 26)))
    dirty = ramp(-0.05, 0.08, 0.92 - vabs(off) / wide * 0.6 - param("dry") * (0.35 + 0.5 * bl)
                 - (fi * 0.25 + we * 0.25 + noise(a / 7, c / 5) * 0.35)) * ends
    al = mix(clean, dirty, param("residue"))
    h = al * mix(0.62 * gauss(off / w) + 0.08, 0.16 + 0.1 * fi, param("residue"))
    return vec4(h, al, clamp(co * 0.6 + bl * 0.4), 0.7)


def shape_splatter():
    """飛沫: 大小の粒。まとまって飛ぶ所とまばらな所がある"""
    co, fi, we, bl = grain_here()
    x, y, a, c = axes()
    x0, y0 = x, y
    x = x + (noise(x / 9, y / 9) - 0.5) * 3.0
    y = y + (noise(x0 / 9, y / 9) - 0.5) * 3.0
    best = num(-50.0)
    for cell, size, k in ((86.0, 17.0, 11.0), (37.0, 7.0, 53.0), (15.0, 3.2, 97.0)):
        gx, gy = x / cell, y / cell
        ix, iy = floor(gx), floor(gy)
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                r = sample(fract((ix + (i + 0.5 + k) + param("seed") * 13) / RAND),
                           fract((iy + (j + 0.5 + k) + param("seed") * 7) / RAND), 0, True)
                dx = (gx - ix - i - (0.15 + r.x * 0.7)) * cell
                dy = (gy - iy - j - (0.15 + r.y * 0.7)) * cell * (1.0 - (r.z - 0.5) * 0.5)
                rad = size * param("drop") * (0.22 + r.z * r.z * r.z * 0.95)
                # 出すかどうかは粒の中心で決める（画素ごとに決めると粒が欠ける）
                mx, my = (ix + (i + 0.5)) * cell, (iy + (j + 0.5)) * cell
                crowd = (ramp(0.30, 0.95, sample(mx / U, my / U, 1).w)
                         * ramp(40.0, 230.0, vmin(vmin(mx, U - mx), vmin(my, U - my))))
                here = ramp(0.0, 0.02, crowd * param("amount") - r.w)
                best = vmax(best, (rad - sqrt(dx * dx + dy * dy)) - (1.0 - here) * 60.0)
    al = ramp(-0.5, 0.7, best)
    h = al * (0.10 + 0.30 * ramp(0.0, 5.0, best) - 0.10 * ramp(5.0, 14.0, best))
    return vec4(h, al * (0.93 + 0.07 * we), clamp(bl), 0.9)


def shape_ground():
    """下地: 白く塗り重ねたキャンバス。不透明"""
    co, fi, we, bl = grain_here()
    x, y, a, c = axes()
    cloud = fbm(x, y, 330, 5)
    cross = noise(y / 8, x / 260) * 0.5 + noise(y / 3, x / 120) * 0.5       # 筋と直交する筆跡
    side = ramp(0.40, 0.62, fbm(x + 90.0, y, 260, 3))
    brush = mix(co * 0.6 + fi * 0.4, cross, side)
    thick = ramp(0.35, 0.65, cloud)
    seam = gauss((noise(x / 230, y / 230) - 0.5) * 230 / 5.0) * ramp(0.45, 0.75, noise(x / 70, y / 70))
    h = 0.28 + we * (0.13 - thick * 0.08) + (brush - 0.5) * 0.13 + (bl - 0.5) * 0.07 + seam * 0.10 * param("thick")
    tone = 0.5 + (cloud - 0.5) * 2.2 + (brush - 0.5) * 0.25 - (0.5 - we) * 0.10
    return vec4(h, 1.0, clamp(tone), 0.2)


# ==================================================================
# 4 色と陰影   入力0=形と厚み 入力1=色A 入力2=色B
# ==================================================================
def expr_color():
    p = pos()
    px = 1.0 / 2 ** SIZE_LOG2
    s = sample(p.x, p.y, 0, True)

    def slope(r):
        a, b = sample(p.x - px * r, p.y - px * r), sample(p.x + px * r, p.y + px * r)
        c, d = sample(p.x + px * r, p.y - px * r), sample(p.x - px * r, p.y + px * r)
        # 光は左上から。左上が低く右下が高い面が明るい
        return (b.x - a.x) + (d.x - c.x) * 0.25
    fine, broad = slope(1.0), slope(4.0)
    k = param("light")
    lit = (fine * 1.3 + broad * 0.55) * k
    shine = ramp(0.10, 0.45, fine * 1.4 + broad * 0.7) * s.w * k
    a, b = sample(0.5, 0.5, 1, True), sample(0.5, 0.5, 2, True)

    def shade(i):
        base = mix(a.ch(i), b.ch(i), s.z)
        up, down = clamp(lit), clamp(0.0 - lit)
        v = base * (1.0 - down * 0.85) + up * (0.10 + base * 0.35) * (1.0 - base * 0.5)
        return clamp(v + shine * 0.16)
    return vec4(shade(0), shade(1), shade(2), clamp(s.y))


def expr_height():
    p = pos()
    return clamp(sample(p.x, p.y, 0, True).x)


# ==================================================================
# 素材の一覧
# ==================================================================
COMMON = {
    "seed":    ("形（シード）",                1, 0, 50, 1.0),
    "dir":     ("筋の向き（0=縦 1=横）",       0, 0, 1, 1.0),
    "grain":   ("きめの大きさ",                1, 0.5, 3, 0.01),
    "width":   ("塗りの幅",                    0.7, 0.05, 0.94, 0.01),
    "height":  ("塗りの高さ",                  0.8, 0.05, 0.94, 0.01),
    "dry":     ("かすれ",                      0.3, 0, 1, 0.01),
    "rough":   ("縁の荒れ",                    1, 0, 3, 0.01),
    "thick":   ("盛り上がり",                  1, 0, 2, 0.01),
    "line":    ("線の太さ",                    4, 1, 16, 0.1),
    "residue": ("0=盛り上がった線 1=汚れの線", 0, 0, 1, 0.01),
    "amount":  ("粒の多さ",                    0.55, 0, 1, 0.01),
    "drop":    ("粒の大きさ",                  1, 0.3, 3, 0.01),
    "light":   ("陰影の強さ",                  1, 0, 2, 0.01),
}
BOX = ["width", "height", "dry", "rough", "thick"]


def rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)) + (1.0,)


#   ID, 表示名, 式, 個別スライダー, 初期値の上書き, 色A, 色B
MATERIALS = [
    ("slab",     "厚塗り面",     shape_slab,     BOX, dict(dir=1, dry=0.18), "2f4a6b", "4d6c90"),
    ("drybrush", "かすれ筋",     shape_drybrush, BOX, dict(dry=0.62, height=0.88), "121722", "33435a"),
    ("scrape",   "削り・剥がれ", shape_scrape,   BOX, dict(dry=0.62), "10131c", "3a3f4a"),
    ("glaze",    "薄塗り",       shape_glaze,    ["width", "height", "dry", "rough"], dict(dry=0.75, width=0.8), "5f83a3", "93aabc"),
    ("impasto",  "厚盛り",       shape_impasto,  BOX, dict(dir=0, dry=0.1), "e4e3df", "f6f5f1"),
    ("ridge",    "稜線",         shape_ridge,    ["height", "line", "residue", "dry"], dict(height=0.9, residue=0), "d9d8d2", "f4f3ee"),
    ("splatter", "飛沫",         shape_splatter, ["amount", "drop"], {}, "11141d", "2c3340"),
    ("ground",   "下地",         shape_ground,   ["thick"], {}, "d6dadb", "f3f2ee"),
]


def material_params(m):
    out = []
    for pid in ["seed", "dir", "grain"] + m[3] + ["light"]:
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
    grain = pixel_processor(graph, "2 筋・布目・まだら", expr_grain(), (s, 0), SIZE_LOG2, F32, [rnd])
    form = pixel_processor(graph, "3 形と厚み", shape(), (s * 2, 0), SIZE_LOG2, F32, [rnd, grain])
    ca = uniform(graph, "色A", rgb(col_a), (s * 2, 240))
    cb = uniform(graph, "色B", rgb(col_b), (s * 2, 420))
    col = pixel_processor(graph, "4 色と陰影", expr_color(), (s * 3, 0), SIZE_LOG2, U8, [form, ca, cb])
    hgt = pixel_processor(graph, "5 厚み書き出し", expr_height(), (s * 3, -240), SIZE_LOG2, U16, [form], color=False)
    add_output(graph, col, "color", (s * 4, 0))
    add_output(graph, hgt, "height", (s * 4, -240))
    return graph


def build():
    app = sd.getContext().getSDApplication()
    package = app.getPackageMgr().newUserPackage()
    print("paint_layers: ノードを作成中…")
    graphs = [build_material(package, m) for m in MATERIALS if not ONLY or m[0] in ONLY]
    try:
        app.getQtForPythonUIMgr().openResourceInEditor(graphs[0])
    except Exception as e:
        warn("グラフを自動で開けない（Explorer からダブルクリックで開いてください）: %s" % e)
    return graphs


if __name__ == "__main__":
    try:
        GRAPHS = build()
        print("paint_layers: 完了（警告 %d 件）" % len(warnings))
    except Exception:
        print("[ERROR] 途中で止まりました。下の文をそのまま送ってください")
        print(traceback.format_exc())
        raise
