# -*- coding: utf-8 -*-
"""
build_sd.py — 液体ワイプ
液体ワイプ用「歪んだ座標マップ」のグラフを Substance 3D Designer に作る。

使い方:
  Windows > Python Editor でこのファイルを開いて実行（▶）
  → 新しいパッケージに liquid_wipe グラフができる。保存は Ctrl+S
  → グラフの何もない所をクリックすると、調整パラメータが Properties に出る

出力:
  liquid_wipe_map : 128x64 / 8bit RGBA。RG=歪んだ横・縦座標、BA=右に1テクセルずらした同じ値
  preview         : 仕上がりの確認用（「プレビュー時刻」を動かすと進む）

ライブラリノードは使わず、Pixel Processor だけで組む（バージョン差で見つからない問題を避けるため）。
"""
import math
import random
import traceback

import sd
from sd.api.sdproperty import SDPropertyCategory, SDPropertyInheritanceMethod
from sd.api.sdbasetypes import float2, int2
from sd.api.sdvaluefloat import SDValueFloat
from sd.api.sdvalueint import SDValueInt
from sd.api.sdvalueint2 import SDValueInt2
from sd.api.sdvaluebool import SDValueBool
from sd.api.sdvaluestring import SDValueString
from sd.api.sdvalueenum import SDValueEnum
from sd.api.sdtypefloat import SDTypeFloat
from sd.api.sbs.sdsbscompgraph import SDSBSCompGraph

# ------------------------------------------------------------------ 作り直しが必要な設定
GRAPH_NAME = "liquid_wipe"
WORK_LOG2 = (10, 10)          # 作業サイズ 1024x1024
MAP_LOG2 = (7, 6)             # 書き出しサイズ 128x64
PREVIEW_LOG2 = (10, 9)        # 確認用 1024x512（実画面は16:9なので少し横長に見える）
WARP_STEPS = 8                # 渦で流す回数
WAVES = 12                    # 渦の元になる波の数
DROPS = 5                     # 滴の数
EXPORT_PNG = ""               # 例: r"C:\work\liquid_wipe_map.png"。空なら書き出さない

# ------------------------------------------------------------------ SDのスライダーになる設定
#        ID            表示名                          初期値  最小   最大  グループ
PARAMS = [
    ("seed",       "形（シード）",                      4.0,  0.0, 20.0, "形"),
    ("swirl",      "渦の強さ",                         1.0,   0.0,  2.0, "形"),
    ("calm",       "下端に残す渦（小さいほど水平）",   0.08,  0.0,  1.0, "形"),
    ("drop_power", "滴の残りやすさ",                   0.17,  0.0,  0.4, "形"),
    ("drop_size",  "滴の大きさ",                       1.0,   0.5,  2.0, "形"),
    ("time",       "プレビュー時刻",                   0.5,   0.0,  1.0, "プレビュー（シェーダー側の値）"),
    ("sharp",      "山の鋭さ",                         0.85,  0.0, 0.95, "プレビュー（シェーダー側の値）"),
    ("height",     "立ち上がる高さ",                   0.16,  0.0,  0.5, "プレビュー（シェーダー側の値）"),
    ("width",      "山の細さ",                         2.5,   1.0,  6.0, "プレビュー（シェーダー側の値）"),
    ("edge",       "縁の太さ",                         0.05,  0.0, 0.12, "プレビュー（シェーダー側の値）"),
]

# 1024角の作業画面から16:9で切り出す範囲（x0, x1, y0, y1）
X0, X1, Y0, Y1 = 0.08, 0.92, 0.26375, 0.73625

IN, OUT = SDPropertyCategory.Input, SDPropertyCategory.Output
FN_OUT = "unique_filter_output"
F32, U8 = "hdr_high_precision", "8_bits_per_channel"
warnings = []


def warn(msg):
    warnings.append(msg)
    print("[WARN] " + msg)


# ==================================================================
# 式 → 関数ノード。Python の式で書いたものを Pixel Processor の中のノードにする
# ==================================================================
class E(object):
    """式の1ノード。t は型（1=float, 2=float2, 4=float4）"""

    def __init__(self, kind, args=(), const=None, t=1):
        self.kind, self.args, self.const, self.t = kind, tuple(args), const, t

    def __add__(self, o): return op("add", self, o)
    def __radd__(self, o): return op("add", o, self)
    def __sub__(self, o): return op("sub", self, o)
    def __rsub__(self, o): return op("sub", o, self)
    def __mul__(self, o): return op("mul", self, o)
    def __rmul__(self, o): return op("mul", o, self)
    def __truediv__(self, o): return op("div", self, o)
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
def clamp(v, a, b): return vmin(vmax(v, a), b)
def mix(a, b, k): return num(a) + (num(b) - a) * k
def powf(a, n): return fn("pow2", fn("log2", vmax(a, 1e-6)) * n)
def gauss(d2): return fn("pow2", d2 * (-1.0 / math.log(2.0)))        # exp(-d2)
def param(name): return E("get_float1", (), ("string", name))
def pos(): return E("get_float2", (), ("string", "$pos"), 2)
def vec2(a, b): return E("vector2", [num(a), num(b)], None, 2)
def vec4(a, b, c, d): return E("vector4", [vec2(a, b), vec2(c, d)], None, 4)
def sample(x, y, nearest=False): return E("samplecol", [vec2(x, y)], ("int2", (0, 0 if nearest else 1)), 4)


def smoothstep(a, b, v):
    k = clamp((v - a) / (b - a), 0.0, 1.0)
    return k * k * (3.0 - 2.0 * k)


PINS = {
    "add": ("a", "b"), "sub": ("a", "b"), "mul": ("a", "b"), "div": ("a", "b"),
    "min": ("a", "b"), "max": ("a", "b"),
    "sin": ("a",), "sqrt": ("a",), "floor": ("a",), "abs": ("a",), "pow2": ("a",), "log2": ("a",),
    "swizzle1": ("vector",), "samplecol": ("pos",),
    "vector2": ("componentsin", "componentslast"), "vector4": ("componentsin", "componentslast"),
}


def emit(func_graph, root):
    """式の木を関数グラフに展開する。同じ式は1つのノードを使い回す"""
    made, depth_count = {}, {}

    def visit(e):
        kids = [visit(a) for a in e.args]
        key = (e.kind, e.const, tuple(k[0] for k in kids))
        if key in made:
            return made[key]
        node = func_graph.newNode("sbs::function::" + e.kind)
        depth = 1 + max([k[2] for k in kids] or [0])
        row = depth_count[depth] = depth_count.get(depth, 0) + 1
        node.setPosition(float2(depth * 150.0, row * 110.0))
        if e.const is not None:
            typ, v = e.const
            val = {"float": lambda: SDValueFloat.sNew(v), "int": lambda: SDValueInt.sNew(v),
                   "int2": lambda: SDValueInt2.sNew(int2(*v)), "string": lambda: SDValueString.sNew(v)}[typ]()
            node.setInputPropertyValueFromId("__constant__", val)
        for pin, k in zip(PINS.get(e.kind, ()), kids):
            k[1].newPropertyConnectionFromId(FN_OUT, node, pin)
        made[key] = (len(made), node, depth)
        return made[key]

    top = visit(root)[1]
    func_graph.setOutputNode(top, True)
    return len(made)


# ==================================================================
# Substance グラフ側
# ==================================================================
def set_absolute(node, pid, value):
    node.setInputPropertyInheritanceMethodFromId(pid, SDPropertyInheritanceMethod.Absolute)
    node.setInputPropertyValueFromId(pid, value)


def find_per_pixel(node):
    ids = [p.getId() for p in node.getProperties(IN)]
    for want in ("perpixel", "pixel"):
        for i in ids:
            if not i.startswith("$") and want in i.lower():
                return node.getPropertyFromId(i, IN)
    raise RuntimeError("Pixel Processor の関数パラメータが見つからない。候補: %s" % ids)


def connect(src, dst, pin=None):
    outs = [p.getId() for p in src.getProperties(OUT) if p.isConnectable()]
    ins = [p.getId() for p in dst.getProperties(IN) if p.isConnectable()]
    src.newPropertyConnectionFromId(FN_OUT if FN_OUT in outs else outs[0], dst, pin if pin in ins else ins[0])


def pixel_processor(graph, title, expr, xy, size, fmt=F32, src=None):
    node = graph.newNode("sbs::compositing::pixelprocessor")
    node.setPosition(float2(float(xy[0]), float(xy[1])))
    node.setInputPropertyValueFromId("colorswitch", SDValueBool.sNew(True))
    set_absolute(node, "$outputsize", SDValueInt2.sNew(int2(*size)))
    set_absolute(node, "$format", SDValueEnum.sFromValueId("sbs::compositing::format", fmt))
    if src is not None:
        connect(src, node)
    prop = find_per_pixel(node)
    func = node.getPropertyGraph(prop) or node.newPropertyGraph(prop, "SDSBSFunctionGraph")
    count = emit(func, expr)
    note(graph, node, title)
    print("  %-22s 関数ノード %d" % (title, count))
    return node


def note(graph, node, text):
    try:
        from sd.api.sdgraphobjectcomment import SDGraphObjectComment
        c = SDGraphObjectComment.sNewAsChild(node)
        c.setPosition(float2(-60.0, 70.0))
        c.setDescription(text)
    except Exception as e:
        warn("コメントを付けられない: %s" % e)


def add_params(graph):
    for pid, label, default, lo, hi, group in PARAMS:
        prop = graph.newProperty(pid, SDTypeFloat.sNew(), IN)
        graph.setPropertyValue(prop, SDValueFloat.sNew(default))
        for key, val in (("label", SDValueString.sNew(label)), ("group", SDValueString.sNew(group)),
                         ("min", SDValueFloat.sNew(lo)), ("max", SDValueFloat.sNew(hi)),
                         ("step", SDValueFloat.sNew(0.01)), ("clamp", SDValueBool.sNew(True))):
            try:
                graph.setPropertyAnnotationValueFromId(prop, key, val)
            except Exception as e:
                warn("パラメータ %s の %s を設定できない: %s" % (pid, key, e))


def add_output(graph, src, name, xy):
    node = graph.newNode("sbs::compositing::output")
    node.setPosition(float2(float(xy[0]), float(xy[1])))
    connect(src, node, "inputNodeOutput")
    for key in ("identifier", "label"):
        node.setAnnotationPropertyValueFromId(key, SDValueString.sNew(name))
    return node


# ==================================================================
# 中身の式
# ==================================================================
def expr_potential():
    """渦の元: 向きの違う波の重ね合わせ。外周で0、下ほど弱くする"""
    rng = random.Random(7)
    p = pos()
    total, power = None, 0.0
    for i in range(WAVES):
        ang = math.pi * (i + rng.uniform(0.1, 0.9)) / WAVES
        k = rng.uniform(2.0, 4.0)
        drift = rng.uniform(0.7, 2.3) * rng.choice((-1, 1))
        a = 1.0 / k
        kx, ky = 2 * math.pi * k * math.cos(ang), 2 * math.pi * k * math.sin(ang)
        wave = sin(p.x * kx + p.y * ky + (param("seed") * drift + rng.uniform(0, 6.28))) * a
        total = wave if total is None else total + wave
        power += (2 * math.pi * k * a) ** 2 / 4.0
    total = total * (1.0 / (2.6 * math.sqrt(power)))         # 傾きの大きい所がほぼ1になるよう正規化
    fade = (smoothstep(0.0, 0.08, p.x) * smoothstep(0.0, 0.08, 1.0 - p.x)
            * smoothstep(0.0, 0.08, p.y) * smoothstep(0.0, 0.08, 1.0 - p.y))
    up = (Y1 - p.y) / (Y1 - Y0)
    quiet = mix(param("calm"), 1.0, smoothstep(0.10, 0.56, up))
    v = total * fade * quiet
    return vec4(v, v, v, 1.0)


def expr_coords_and_flow():
    """RG=横と縦の座標、BA=渦の流れ（微分して90度回したもの）"""
    p, d = pos(), 2.0 / 1024
    gx = (sample(p.x + d, p.y).x - sample(p.x - d, p.y).x) / (2 * d)
    gy = (sample(p.x, p.y + d).x - sample(p.x, p.y - d).x) / (2 * d)
    return vec4(p.x, 1.0 - p.y, 0.0 - gy, gx)


def expr_warp():
    """流れに沿って少しだけずらす（WARP_STEPS 回つなぐ）"""
    p = pos()
    here = sample(p.x, p.y)
    amp = param("swirl") * 0.016
    there = sample(p.x + here.z * amp, p.y + here.w * amp)
    return vec4(there.x, there.y, here.z, here.w)


def expr_drops():
    """縦座標に小さな山を足して、ちぎれて残る滴を作る"""
    rng = random.Random(3)
    p = pos()
    here = sample(p.x, p.y)
    total = num(0.0)
    for i in range(DROPS):
        def wander(lo, hi):
            return mix(lo, hi, 0.5 + 0.5 * sin(param("seed") * rng.uniform(0.8, 2.6) + rng.uniform(0, 6.28)))
        cx = wander(0.13, 0.30) if i % 2 else wander(0.70, 0.87)
        cy = wander(0.30, 0.55)
        r = param("drop_size") * rng.uniform(0.010, 0.016)
        dx, dy = p.x - cx, (p.y - cy) / 1.4
        total = total + gauss((dx * dx + dy * dy) / (2.0 * r * r))
    lift = total * param("drop_power") * (Y1 - Y0)
    return vec4(here.x, here.y + lift, 0.0, 1.0)


def expr_crop():
    """16:9で切り出し、横-1.25〜1.25・縦-0.15〜1.25 を 0〜1 に収める"""
    p = pos()
    c = sample(mix(X0, X1, p.x), mix(Y0, Y1, p.y))
    s = (c.x - X0) * (2.0 / (X1 - X0)) - 1.0
    u = (c.y - (1.0 - Y1)) / (Y1 - Y0)
    return vec4(clamp(s / 2.5 + 0.5, 0.0, 1.0), clamp((u + 0.15) / 1.4, 0.0, 1.0), 0.0, 1.0)


def expr_pack():
    """BA に右隣の1テクセルを入れる。8bitにした後でずらすので値が食い違わない"""
    p, w = pos(), float(2 ** MAP_LOG2[0])
    a = sample(p.x, p.y, nearest=True)
    b = sample(vmin(p.x + 1.0 / w, 1.0 - 0.4 / w), p.y, nearest=True)
    return vec4(a.x, a.y, b.x, b.y)


def expr_time():
    """確認用: 実機と同じ2回読みで座標を復元し、R=消える時刻 G=縁に変わる時刻 を出す"""
    W, H = float(2 ** MAP_LOG2[0]), float(2 ** MAP_LOG2[1])
    p = pos()
    px, py = p.x * (W - 2) + 1.0, p.y * (H - 2) + 1.0
    ix, iy = floor(px), floor(py)
    fx, fy = px - ix, py - iy
    e = 0.5 * (0.5 + fx - sqrt(0.25 + fx - fx * fx))
    al = 0.5 * (1.0 - fx) * (1.0 - fx) / (1.0 - e)
    s = 1.0 - 0.5 * fy * fy
    w0 = 0.5 * (1.0 - fy) * (1.0 - fy)
    tx = (ix - 0.5 + e) / W
    q1 = sample(tx, (iy + 1.5) / H)
    q0 = sample(tx, (iy - 0.5 + (s - w0) / s) / H)

    def channel(i):
        return mix(mix(q1.ch(i + 2), q0.ch(i + 2), s), mix(q1.ch(i), q0.ch(i), s), al)
    qx, qy = channel(0) * 2.5 - 1.25, channel(1) * 1.4 - 0.15

    def vanish(x, y):
        c = powf(1.0 - x * x, param("width"))
        d = y - param("height")
        return y - param("sharp") * c * 0.5 * (d + sqrt(d * d + 0.0025))
    w = param("edge") * (1.0 + 0.45 * smoothstep(0.15, 0.5, qy) * sin(qx * 5.0 + qy * 4.0))
    a = vanish(qx, qy)
    b = vmin(a, vanish(qx - clamp(qx, -1.0, 1.0) * 0.45 * w, qy - w))
    return vec4(a, b, 0.0, 1.0)


def expr_shade():
    """確認用: 黒＝抜けた所 / 青＝縁 / 白＝幕"""
    p = pos()
    dx, dy = 1.0 / 2 ** PREVIEW_LOG2[0], 1.0 / 2 ** PREVIEW_LOG2[1]
    c, r, d = sample(p.x, p.y), sample(p.x + dx, p.y), sample(p.x, p.y + dy)
    t = param("time")
    tt = mix(-0.02, 1.25, t * t)

    def cover(i):
        width = vabs(r.ch(i) - c.ch(i)) + vabs(d.ch(i) - c.ch(i))
        return clamp((c.ch(i) - tt) / vmax(width, 1e-5) + 0.5, 0.0, 1.0)
    a, b = cover(0), cover(1)
    return vec4(a * mix(0.2, 1.0, b), a * mix(0.4, 1.0, b), a, 1.0)


# ==================================================================
def build():
    app = sd.getContext().getSDApplication()
    package = app.getPackageMgr().newUserPackage()
    graph = SDSBSCompGraph.sNew(package)
    graph.setIdentifier(GRAPH_NAME)
    add_params(graph)
    print("liquid_wipe: ノードを作成中…")

    step = 220.0
    n = pixel_processor(graph, "1 渦の元", expr_potential(), (0, 0), WORK_LOG2)
    n = pixel_processor(graph, "2 座標と流れ", expr_coords_and_flow(), (step, 0), WORK_LOG2, src=n)
    x = step * 2
    for i in range(WARP_STEPS):
        n = pixel_processor(graph, "3 流す %d/%d" % (i + 1, WARP_STEPS), expr_warp(), (x, 0), WORK_LOG2, src=n)
        x += step
    n = pixel_processor(graph, "4 滴", expr_drops(), (x, 0), WORK_LOG2, src=n)
    n = pixel_processor(graph, "5 切り出し 8bit", expr_crop(), (x + step, 0), MAP_LOG2, U8, src=n)
    m = pixel_processor(graph, "6 RGBAに詰める", expr_pack(), (x + step * 2, 0), MAP_LOG2, U8, src=n)
    add_output(graph, m, "liquid_wipe_map", (x + step * 3, 0))
    t = pixel_processor(graph, "確認用 時刻", expr_time(), (x + step * 3, 260), PREVIEW_LOG2, src=m)
    v = pixel_processor(graph, "確認用 色", expr_shade(), (x + step * 4, 260), PREVIEW_LOG2, U8, src=t)
    add_output(graph, v, "preview", (x + step * 5, 260))

    try:
        app.getQtForPythonUIMgr().openResourceInEditor(graph)
    except Exception as e:
        warn("グラフを自動で開けない（Explorer からダブルクリックで開いてください）: %s" % e)

    if EXPORT_PNG:
        try:
            graph.compute()
            prop = [p for p in m.getProperties(OUT) if p.isConnectable()][0]
            m.getPropertyValue(prop).get().save(EXPORT_PNG)
            print("書き出し: " + EXPORT_PNG)
        except Exception as e:
            warn("書き出しに失敗: %s" % e)
    return graph


if __name__ == "__main__":
    try:
        build()
        print("liquid_wipe: 完了（警告 %d 件）" % len(warnings))
    except Exception:
        print("[ERROR] 途中で止まりました。下の文をそのまま送ってください")
        print(traceback.format_exc())
        raise
