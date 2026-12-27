# -*- coding: utf-8 -*-
"""
simulate.py — build_sd.py を疑似 SD の上で実行し、できたノードをそのまま計算して画像にする
  python simulate.py   → out/*.png（透過） / preview.png
必要なもの: Python 3, numpy, opencv-python

ノードの入出力名は、SD 16.0.5 の実機で記録された一覧（公開資料）と照合し、無い名前を使うと止まる。
Perlin Noise は似た模様の代用で、SD と同じ模様にはならない。ほかのノードは資料どおりの計算。
"""
import os, runpy, sys, types
import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SYS = {"$outputsize", "$format", "$randomseed", "$tiling", "$pixelsize", "$pixelratio"}
# 種類: (入力, 出力, パラメータ)。* は実機の記録がなく、記憶で書いたもの
NODES = {
    "blend": (["source", "destination", "opacity"], "unique_filter_output", {"opacitymult": float, "blendingmode": int}),
    "levels": (["input1"], "unique_filter_output", {k: tuple for k in ("levelinlow", "levelinhigh", "leveloutlow", "levelouthigh")}),
    "transformation": (["input1"], "unique_filter_output", {"matrix22": tuple, "offset": tuple}),
    "directionalwarp": (["input1", "inputintensity"], "unique_filter_output", {"intensity": float, "intensityoffset": float, "warpangle": float}),
    "uniform": ([], "unique_filter_output", {"colorswitch": bool, "outputcolor": tuple}),
    "output": (["inputNodeOutput"], None, {}),
    "shuffle": (["input1", "input2"], "unique_filter_output", {k: int for k in ("channelred", "channelgreen", "channelblue", "channelalpha")}),   # *
    "perlin_noise": ([], "output", {"scale": int, "disorder": float}),
    "gradient_axial": ([], "output", {"point_1": tuple, "point_2": tuple}),
}

class V(object):
    def __init__(self, v): self.v = v
    @classmethod
    def sNew(cls, *a): return cls(a[0].v if a and isinstance(a[0], V) else (a[0] if a else None))
    @classmethod
    def sFromValueId(cls, t, v): return cls(v)
class Tup(V):
    def __init__(self, *a): self.v = tuple(a)
class Prop(object):
    def __init__(self, i, c): self.i, self.c = i, c
    def getId(self): return self.i
    def isConnectable(self): return self.c

class Node(object):
    def __init__(self, kind):
        self.kind = kind.split("::")[-1]
        assert self.kind in NODES or self.kind == "get_float1", kind
        self.vals, self.src, self.link = {}, {}, {}
    def setPosition(self, p): pass
    def setInputPropertyInheritanceMethodFromId(self, i, m): assert i in SYS
    def setInputPropertyValueFromId(self, i, v):
        if self.kind != "get_float1" and i not in SYS:
            t = NODES[self.kind][2][i]
            assert isinstance(v.v, t), (self.kind, i, v.v)
        self.vals[i] = v.v
    def setAnnotationPropertyValueFromId(self, i, v): self.vals["@" + i] = v.v
    def newPropertyConnectionFromId(self, out, dst, pin):
        assert out == NODES[self.kind][1] and pin in NODES[dst.kind][0] and pin not in dst.src, (out, dst.kind, pin)
        dst.src[pin] = self
    def getProperties(self, cat):
        i, o, p = NODES[self.kind]
        return [Prop(o, True)] if cat == "out" else [Prop(k, True) for k in i] + [Prop(k, False) for k in p]
    def getPropertyFromId(self, i, cat): assert i in NODES[self.kind][2]; return Prop(i, False)
    def getPropertyGraph(self, p): return None
    def newPropertyGraph(self, p, t): self.link[p.i] = Graph(); return self.link[p.i]

class Graph(object):
    def __init__(self): self.nodes, self.params, self.name, self.vals, self.out = [], {}, "", {}, None
    @classmethod
    def sNew(cls, pkg): return cls()
    def setIdentifier(self, n): self.name = n
    def newNode(self, k): self.nodes.append(Node(k)); return self.nodes[-1]
    def newInstanceNode(self, r): return self.newNode(r)
    def setInputPropertyValueFromId(self, i, v): self.vals[i] = v.v
    def newProperty(self, i, t, c): assert i not in self.params; return Prop(i, False)
    def setPropertyValue(self, p, v): self.params[p.i] = v.v
    def setPropertyAnnotationValueFromId(self, p, k, v): pass
    def setOutputNode(self, n, on): self.out = n

class Any(object):
    def __getattr__(self, k): return lambda *a, **kw: Any()

def load():
    def mod(name, **kw):
        m = types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m
    NS = types.SimpleNamespace
    pkg = lambda f: NS(findResourceFromUrl=lambda i: i if i in NODES else None)
    app = NS(getPackageMgr=lambda: NS(newUserPackage=lambda: None, loadUserPackage=pkg), getPath=lambda k: "/sd",
             getQtForPythonUIMgr=lambda: Any())
    mod("sd", getContext=lambda: NS(getSDApplication=lambda: app)); mod("sd.api"); mod("sd.api.sbs")
    mod("sd.api.sdproperty", SDPropertyCategory=NS(Input="in", Output="out"), SDPropertyInheritanceMethod=NS(Absolute=0, RelativeToParent=1))
    mod("sd.api.sdbasetypes", float2=Tup, float4=Tup, int2=Tup, ColorRGBA=Tup)
    for n in "Float Float2 Float4 Int Int2 Bool String Enum ColorRGBA".split():
        mod("sd.api.sdvalue" + n.lower(), **{"SDValue" + n: V})
    mod("sd.api.sdtypefloat", SDTypeFloat=V)
    mod("sd.api.sdapplication", SDApplicationPath=NS(DefaultResourcesDir=0))
    mod("sd.api.sbs.sdsbscompgraph", SDSBSCompGraph=Graph)
    mod("sd.api.sdgraphobjectcomment", SDGraphObjectComment=NS(sNewAsChild=lambda n: Any()))
    import glob
    real = glob.glob; glob.glob = lambda p, **k: [p]
    try: ns = runpy.run_path(os.path.join(HERE, "build_sd.py"), run_name="__main__")
    finally: glob.glob = real
    return {g.name: g for g in ns["GRAPHS"]}

# ------------------------------------------------------------------ 計算
def perlin(n, scale, seed):
    """繰り返しのある Perlin（2オクターブ）。0〜1、平均0.5"""
    out = np.zeros((n, n), np.float32)
    for o, amp in ((1, 1.0), (2, 0.35)):
        s = scale * o
        a = np.random.default_rng([seed & 0xffff, scale, o]).random((s, s), np.float32) * 2 * np.pi
        gx, gy = np.cos(a), np.sin(a)
        t = (np.arange(n, dtype=np.float32) + .5) / n * s
        i = np.floor(t).astype(int); f = t - i; i %= s; j = (i + 1) % s
        w = f * f * f * (f * (f * 6 - 15) + 10)
        fx, fy, wx, wy = f[None], f[:, None], w[None], w[:, None]
        def d(yi, xi, dx, dy): return gx[yi][:, xi] * dx + gy[yi][:, xi] * dy
        top = d(i, i, fx, fy) * (1 - wx) + d(i, j, fx - 1, fy) * wx
        bot = d(j, i, fx, fy - 1) * (1 - wx) + d(j, j, fx - 1, fy - 1) * wx
        out += amp * (top * (1 - wy) + bot * wy)
    return np.clip(0.5 + out * 0.62, 0, 1).astype(np.float32)

def sample(a, u, v):
    n = a.shape[0]
    p = cv2.copyMakeBorder(a, 1, 1, 1, 1, cv2.BORDER_WRAP)
    return cv2.remap(p, (np.mod(u, 1) * n + .5).astype(np.float32), (np.mod(v, 1) * n + .5).astype(np.float32), cv2.INTER_LINEAR)

def render(graph, seed=0, params=None, size=None):
    n = 2 ** (size or graph.vals["$outputsize"][0])
    P = dict(graph.params)
    for k, v in (params or {}).items(): assert k in P, k; P[k] = v
    t = (np.arange(n, dtype=np.float32) + .5) / n
    X, Y = np.meshgrid(t, t)
    left = {}
    for x in graph.nodes:
        for s in x.src.values(): left[s] = left.get(s, 0) + 1
    val, res = {}, {}
    for x in graph.nodes:                       # 作られた順 = 依存順
        g = lambda i, d: P[x.link[i].out.vals["__constant__"]] if i in x.link else x.vals.get(i, d)
        i = {k: val[s] for k, s in x.src.items()}
        k = x.kind
        if k == "perlin_noise": r = perlin(n, x.vals["scale"], seed * 1009 + x.vals["$randomseed"])
        elif k == "gradient_axial":
            (ax, ay), (bx, by) = x.vals["point_1"], x.vals["point_2"]
            q = (bx - ax) ** 2 + (by - ay) ** 2
            r = ((X - ax) * (bx - ax) + (Y - ay) * (by - ay)) / q
        elif k == "uniform": r = np.empty((n, n, 4), np.float32); r[:] = x.vals["outputcolor"]
        elif k == "transformation":
            a, b, c, d = x.vals["matrix22"]; ox, oy = x.vals["offset"]
            r = sample(i["input1"], a * (X - .5) + c * (Y - .5) + .5 + ox, b * (X - .5) + d * (Y - .5) + .5 + oy)
        elif k == "levels":
            lo, hi, ol, oh = (x.vals[p][0] for p in ("levelinlow", "levelinhigh", "leveloutlow", "levelouthigh"))
            r = np.clip((i["input1"] - lo) / (hi - lo), 0, 1) * (oh - ol) + ol
        elif k == "blend":
            s, d, op = i["source"], i["destination"], g("opacitymult", 1.0)
            assert s.ndim == d.ndim, "グレーとカラーは混ぜられない"
            if "opacity" in i:
                assert i["opacity"].ndim == 2
                op = i["opacity"] * op if s.ndim == 2 else (i["opacity"] * op)[..., None]
            m = x.vals["blendingmode"]
            f = [lambda: s, lambda: d + s, lambda: d - s, lambda: d * s, lambda: d + 2 * s - 1,
                 lambda: np.maximum(s, d), lambda: np.minimum(s, d)][m]()
            r = d + (f - d) * op
        elif k == "directionalwarp":
            an = x.vals["warpangle"] * 2 * np.pi
            q = (i["inputintensity"] - x.vals["intensityoffset"]) * g("intensity", 0) / 256
            r = sample(i["input1"], X - q * np.cos(an), Y - q * np.sin(an))
        elif k == "shuffle":
            c = [x.vals[p] for p in ("channelred", "channelgreen", "channelblue", "channelalpha")]
            r = np.dstack([i["input1" if q < 4 else "input2"][..., q % 4] for q in c])
        elif k == "output": res[x.vals["@identifier"]] = i["inputNodeOutput"]; r = None
        if r is not None: val[x] = np.round(np.clip(r, 0, 1) * 65535).astype(np.float32) / 65535
        for s in x.src.values():
            left[s] -= 1
            if not left[s]: del val[s]
    return res

def on(c, bg):
    return c[..., :3] * c[..., 3:] + np.float32(bg) * (1 - c[..., 3:])

def save(name, a):
    a = np.clip(a, 0, 1)
    cv2.imwrite(os.path.join(HERE, name), np.uint8((a[..., [2, 1, 0] + ([3] if a.shape[2] == 4 else [])]) * 255 + .5))

def row_of(job):
    name, gr = job
    w, g, row = 470, 10, []
    for seed in (1, 2, 3, 4):
        r = render(gr, seed)
        if seed == 1:
            save("out/%s_color.png" % name, r["color"])
            cv2.imwrite(os.path.join(HERE, "out", name + "_height.png"), np.uint16(r["height"] * 65535))
        c = cv2.resize(on(r["color"], (.95, .945, .935)), (w, w), interpolation=cv2.INTER_AREA)
        row.append(np.pad(c, ((g // 2,) * 2, (g // 2,) * 2, (0, 0)), constant_values=.62))
    return np.hstack(row)

def work(i): return row_of(global_jobs[i])

if __name__ == "__main__":
    from multiprocessing import get_context
    graphs = load()
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    global_jobs = list(graphs.items())
    with get_context("fork").Pool(2) as pool:
        rows = pool.map(work, range(len(global_jobs)), chunksize=1)
    save("preview.png", np.vstack(rows))
