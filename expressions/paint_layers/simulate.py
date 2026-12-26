# -*- coding: utf-8 -*-
"""
simulate.py — build_sd.py を疑似 SD の上で実行し、できたノードグラフをそのまま計算して画像にする

  python simulate.py            素材8種を out/ に書き出し、一覧 textures.png を作る
必要なもの: Python 3, numpy, opencv-python, gcc（OpenMP）

式を書き写すのではなく、build_sd.py が newNode / newPropertyConnectionFromId で
組んだノードを読み取って C に変換して計算する。型と未接続ピンもここで検査する。
"""
import ctypes, hashlib, os, runpy, subprocess, sys, tempfile, types
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

# ------------------------------------------------------------------ 疑似 sd モジュール
class V(object):
    """値。SDValueXxx.sNew(...) と float2 などの両方をこれで済ませる"""
    def __init__(self, v): self.v = v
    @classmethod
    def sNew(cls, *a): return cls(a[0].v if a and isinstance(a[0], V) else (a[0] if a else None))
    @classmethod
    def sFromValueId(cls, t, v): return cls(v)

class Tup(V):
    def __init__(self, *a): self.v = tuple(a)

class Prop(object):
    def __init__(self, i, conn): self.i, self.conn = i, conn
    def getId(self): return self.i
    def isConnectable(self): return self.conn

FN = {  # 種類: (入力ピンと型, 出力の型)
    **{k: ({"a": 1, "b": 1}, 1) for k in ("add", "sub", "mul", "div", "min", "max")},
    **{k: ({"a": 1}, 1) for k in ("sin", "sqrt", "floor", "abs", "pow2")},
    "swizzle1": ({"vector": 4}, 1), "samplecol": ({"pos": 2}, 4),
    "vector2": ({"componentsin": 1, "componentslast": 1}, 2),
    "vector4": ({"componentsin": 2, "componentslast": 2}, 4),
    "const_float1": ({}, 1), "get_float1": ({}, 1), "get_float2": ({}, 2)}

class Node(object):
    def __init__(self, kind): self.kind, self.vals, self.src, self.func = kind.split("::")[-1], {}, {}, None
    def setPosition(self, p): pass
    def setInputPropertyInheritanceMethodFromId(self, i, m): pass
    def setInputPropertyValueFromId(self, i, v): self.vals[i] = v.v
    def setAnnotationPropertyValueFromId(self, i, v): self.vals["@" + i] = v.v
    def newPropertyConnectionFromId(self, out, dst, pin):
        assert out == "unique_filter_output" and pin not in dst.src
        if dst.kind in FN: assert pin in FN[dst.kind][0], (dst.kind, pin)
        dst.src[pin] = self
    def getProperties(self, cat):
        if cat == "out": return [Prop("unique_filter_output", True)]
        if self.kind == "output": return [Prop("inputNodeOutput", True)]
        pins = ["input"] + ["input:%d" % i for i in range(1, len(self.src) + 1)] if self.kind == "pixelprocessor" else []
        return [Prop(p, True) for p in pins] + [Prop("$outputsize", False), Prop("perpixel", False)]
    def getPropertyFromId(self, i, cat): return Prop(i, False)
    def getPropertyGraph(self, p): return self.func
    def newPropertyGraph(self, p, t): self.func = Graph(); return self.func

class Graph(object):
    def __init__(self): self.nodes, self.params, self.name, self.out = [], {}, "", None
    @classmethod
    def sNew(cls, pkg): return cls()
    def setIdentifier(self, n): self.name = n
    def newNode(self, k): n = Node(k); self.nodes.append(n); return n
    def newProperty(self, i, t, c): return Prop(i, False)
    def setPropertyValue(self, p, v): self.params[p.i] = v.v
    def setPropertyAnnotationValueFromId(self, p, k, v): pass
    def setOutputNode(self, n, on): self.out = n

class Any(object):
    def __getattr__(self, k): return lambda *a, **kw: Any()

def install():
    def mod(name, **kw):
        m = types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m; return m
    mod("sd", getContext=lambda: Any()); mod("sd.api"); mod("sd.api.sbs")
    mod("sd.api.sdproperty", SDPropertyCategory=types.SimpleNamespace(Input="in", Output="out"),
        SDPropertyInheritanceMethod=types.SimpleNamespace(Absolute=0))
    mod("sd.api.sdbasetypes", float2=Tup, int2=Tup, ColorRGBA=Tup)
    for n in "Float Int Int2 Bool String Enum ColorRGBA".split():
        mod("sd.api.sdvalue" + n.lower(), **{"SDValue" + n: V})
    mod("sd.api.sdtypefloat", SDTypeFloat=V)
    mod("sd.api.sbs.sdsbscompgraph", SDSBSCompGraph=Graph)
    mod("sd.api.sdgraphobjectcomment", SDGraphObjectComment=types.SimpleNamespace(sNewAsChild=lambda n: Any()))

# ------------------------------------------------------------------ 関数グラフ → C
HEAD = """#include <math.h>
typedef struct {const float*d; int n;} Tex;
typedef struct {float v[4];} F4; typedef struct {float v[2];} F2;
static inline int wr(int i,int n){i%=n; return i<0?i+n:i;}
static inline F4 smp(Tex t,F2 p,int lin){F4 o; float x=p.v[0]*t.n,y=p.v[1]*t.n;
 if(!lin){const float*a=t.d+4*((long)wr((int)floorf(y),t.n)*t.n+wr((int)floorf(x),t.n));for(int c=0;c<4;c++)o.v[c]=a[c];return o;}
 x-=.5f;y-=.5f;float fx=floorf(x),fy=floorf(y);int X=wr((int)fx,t.n),Y=wr((int)fy,t.n),X1=wr(X+1,t.n),Y1=wr(Y+1,t.n);fx=x-fx;fy=y-fy;
 for(int c=0;c<4;c++){float a=t.d[4*((long)Y*t.n+X)+c],b=t.d[4*((long)Y*t.n+X1)+c],e=t.d[4*((long)Y1*t.n+X)+c],f=t.d[4*((long)Y1*t.n+X1)+c];
 o.v[c]=(a+(b-a)*fx)*(1-fy)+(e+(f-e)*fx)*fy;}return o;}
"""
def to_c(func, color):
    ids, body, names = {}, [], []
    for i, n in enumerate(func.nodes):          # 作られた順 = 依存順
        ids[n] = i
        pins, _ = FN[n.kind]
        assert set(n.src) == set(pins), (n.kind, n.src.keys())
        for p, t in pins.items():
            got = FN[n.src[p].kind][1]
            assert got == t or (n.kind == "swizzle1" and got in (2, 4)), (n.kind, p)
        a = ["n%d" % ids[n.src[p]] for p in pins]
        c = n.vals.get("__constant__")
        k = n.kind
        if k == "const_float1": t, e = "float", "%.9ef" % c
        elif k == "get_float1":
            if c not in names: names.append(c)
            t, e = "float", "P[%d]" % names.index(c)
        elif k == "get_float2": assert c == "$pos"; t, e = "F2", "pos"
        elif k == "samplecol": t, e = "F4", "smp(T[%d],%s,%d)" % (c[0], a[0], c[1])
        elif k == "swizzle1": t, e = "float", "%s.v[%d]" % (a[0], c)
        elif k == "vector2": t, e = "F2", "{{%s,%s}}" % tuple(a)
        elif k == "vector4": t, e = "F4", "{{%s.v[0],%s.v[1],%s.v[0],%s.v[1]}}" % (a[0], a[0], a[1], a[1])
        elif k in ("min", "max"): t, e = "float", "%s%s%s?%s:%s" % (a[0], "<" if k == "min" else ">", a[1], a[0], a[1])
        elif k in ("add", "sub", "mul", "div"): t, e = "float", a[0] + dict(add="+", sub="-", mul="*", div="/")[k] + a[1]
        else: t, e = "float", {"sin": "sinf", "sqrt": "sqrtf", "floor": "floorf", "abs": "fabsf", "pow2": "exp2f"}[k] + "(%s)" % a[0]
        body.append("%s n%d=%s;" % (t, i, e))
    assert FN[func.out.kind][1] == (4 if color else 1)
    o = "n%d" % ids[func.out]
    put = "".join("o[%d]=%s;" % (c, (o + ".v[%d]" % c) if color else (o if c < 3 else "1")) for c in range(4))
    src = HEAD + ("void run(float*O,int N,const Tex*T,const float*P){\n#pragma omp parallel for schedule(dynamic,16)\n"
        "for(int Y=0;Y<N;Y++)for(int X=0;X<N;X++){float*o=O+4*((long)Y*N+X);F2 pos={{(X+.5f)/N,(Y+.5f)/N}};\n%s\n%s}}\n"
        % ("\n".join(body), put))
    return src, names

class Tex(ctypes.Structure):
    _fields_ = [("d", ctypes.c_void_p), ("n", ctypes.c_int)]

_libs = {}
def compiled(node):
    if node in _libs: return _libs[node]
    src, names = to_c(node.func, node.vals["colorswitch"])
    base = os.path.join(tempfile.gettempdir(), "sdsim_" + hashlib.md5(src.encode()).hexdigest())
    if not os.path.exists(base + ".so"):
        open(base + ".c", "w").write(src)
        subprocess.check_call(["gcc", "-O2", "-march=native", "-fno-math-errno", "-fopenmp", "-shared", "-fPIC", base + ".c", "-o", base + ".so", "-lm"])
    _libs[node] = (ctypes.CDLL(base + ".so").run, names)
    return _libs[node]

_rand = {}
def render(graph, params=None, colors=None, want=("color",)):
    """グラフを計算して {出力名: RGBA float} を返す。params / colors はスライダーと色ノードの上書き"""
    P = dict(graph.params)
    for k, v in (params or {}).items():
        assert k in P, (graph.name, k); P[k] = v
    cols, done = list(colors or []), {}
    unis = [n for n in graph.nodes if n.kind == "uniform"]
    def ev(n):
        if n in done: return done[n]
        size = 2 ** n.vals["$outputsize"][0]
        if n.kind == "uniform":
            c = cols[unis.index(n)] if cols else n.vals["outputcolor"]
            r = np.empty((size, size, 4), np.float32); r[:] = c
        else:
            inp = [ev(n.src[p]) for p in sorted(n.src, key=lambda s: int((s + ":0").split(":")[1]))]
            run, names = compiled(n)
            T = (Tex * max(1, len(inp)))(*[Tex(a.ctypes.data, a.shape[0]) for a in inp])
            r = np.empty((size, size, 4), np.float32)
            run(r.ctypes.data_as(ctypes.c_void_p), size, T, (ctypes.c_float * max(1, len(names)))(*[P[k] for k in names]))
            f = n.vals["$format"]
            if f != "hdr_high_precision":
                q = 255.0 if f.startswith("8") else 65535.0
                r = np.round(np.clip(r, 0, 1) * q) / np.float32(q)
        done[n] = r
        return r
    result = {n.vals["@identifier"]: ev(n.src["inputNodeOutput"]) for n in graph.nodes
            if n.kind == "output" and n.vals["@identifier"] in want}
    done.clear()                                # 途中の画像をすぐ手放す（大きいので）
    return result

def load():
    install()
    ns = runpy.run_path(os.path.join(HERE, "build_sd.py"), run_name="__main__")
    return {g.name: g for g in ns["GRAPHS"]}, ns

if __name__ == "__main__":
    import cv2
    graphs, ns = load()
    out = os.path.join(HERE, "out"); os.makedirs(out, exist_ok=True)
    cells = []
    for m in ns["MATERIALS"]:
        r = render(graphs[m[0]], want=("color", "height"))
        c, h = r["color"], r["height"][..., 0]
        assert np.isfinite(c).all() and np.isfinite(h).all()
        cv2.imwrite(os.path.join(out, m[0] + "_color.png"), np.uint8(c[..., [2, 1, 0, 3]] * 255 + .5))
        cv2.imwrite(os.path.join(out, m[0] + "_height.png"), np.uint16(h * 65535 + .5))
        light = m[0] in ("impasto", "ridge")
        bg = np.float32([0.42, 0.47, 0.53] if light else [0.93, 0.925, 0.91])
        v = c[..., :3] * c[..., 3:] + bg * (1 - c[..., 3:])
        print("%-9s 不透明度の平均 %.2f  厚み %.2f〜%.2f" % (m[0], c[..., 3].mean(), h.min(), h.max()))
        cells.append(cv2.resize(v, (760, 760), interpolation=cv2.INTER_AREA))
    g = 16
    sheet = np.ones((760 * 2 + g * 3, 760 * 4 + g * 5, 3), np.float32)
    for i, v in enumerate(cells):
        y, x = g + (i // 4) * (760 + g), g + (i % 4) * (760 + g)
        sheet[y:y + 760, x:x + 760] = v
    cv2.imwrite(os.path.join(HERE, "textures.png"), np.uint8(sheet[..., ::-1] * 255 + .5))
