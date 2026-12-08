"""
ink_splat の numpy プレビュー (Houdini なしで形を確認する)

    python preview_numpy.py [seed]   -> preview.png

build_houdini.py の gen / ink_sdf (VEX) と同じロジック・同じ SDF の式を numpy で再現したもの。
乱数の出方は Houdini と違うので、同じ seed でも形は一致しない (傾向の確認用)。
必要: numpy, matplotlib, scipy, shapely
"""
import numpy as np
from scipy.spatial import Voronoi
from shapely.geometry import Polygon, Point
from shapely.ops import unary_union

# ===========================================================================
# 生成 (gen wrangle 相当) と SDF
# ===========================================================================


P = dict(
    seed=0,
    # body
    body_radius=0.55, body_elong=1.25, body_lumps=7, body_lump_size=0.35, body_irreg=0.25,
    # direction
    dir_angle=35.0, dir_rand=40.0, directionality=0.0, forward_bias=0.6,
    # tendrils (飛沫線)
    tendrils=12, ten_len_min=0.7, ten_len_max=1.6, ten_len_bias=1.8, long_chance=0.2, long_scale=1.8, stub_chance=0.25, fan_angle=50.0, breakup_count=1, breakup_size=0.5, breakup_elong=0.0, breakup_gap=0.05, breakup_point=0.8, angle_jitter=0.35, length_rhythm=0.0, rhythm_period=3, ten_width_min=0.03, ten_width_max=0.13, ten_width_bias=1.3, root_blend=2.2, ten_thin=0.3,
    root_power=1.2, bulb_power=6.0, bulb_min=0.3, bulb_max=2.0, bulb_bias=1.5, bulb_chance=0.85,
    wobble=0.05, waves=1.2, bend=0.12, segs=16, detach=0.35,
    # streaks (長い細線)
    streaks=0, streak_len=2.6, streak_width=0.016, streak_breaks=0.25,
    # droplets
    drops=40, drop_spread=1.9, drop_rmin=0.015, drop_rmax=0.12, drop_bias=2.5,
    drop_tail=1.0, drop_tail_chance=0.6, splash_scale=1.0,
    # look
    smooth=0.07, edge_amp=0.008, edge_freq=4.0,
)


class R:
    """Houdini の rand(set(seed, i, k)) 相当の決定的乱数 (値は Houdini と一致しない)"""
    def __init__(self, seed):
        self.seed = seed

    def __call__(self, i, k):
        return np.random.default_rng([self.seed + 7, i, k]).uniform()


def rot(v, ang):
    c, s = np.cos(ang), np.sin(ang)
    return np.array([c*v[0] - s*v[1], s*v[0] + c*v[1]])


def generate(p):
    r = R(int(p["seed"]))
    global TENDRILS
    TENDRILS = []
    prims = []
    seed = int(p["seed"])
    axis_ang = np.radians(p["dir_angle"] + (r(0, 1) - 0.5) * 2 * p["dir_rand"])
    AX = np.array([np.cos(axis_ang), np.sin(axis_ang)])
    D = p["directionality"]
    k = p["smooth"]

    aofs = r(0, 9) * 2 * np.pi
    pat = [1.0, 0.2, 0.55, 0.3, 0.75, 0.15]

    nt = p["tendrils"]
    fanr = min(np.radians(p["fan_angle"]), 2 * np.pi)
    ndir = int(np.floor(nt * D + 0.5))
    nfwd = int(np.floor(ndir * p["forward_bias"] + 0.5))
    nback = ndir - nfwd
    nrest = nt - ndir

    def pick_angle(i, salt):
        if i < nfwd:
            a0, aw, idx, cnt, dr = axis_ang - fanr / 2, fanr, i, nfwd, True
        elif i < ndir:
            a0, aw, idx, cnt, dr = axis_ang + np.pi - fanr / 2, fanr, i - nfwd, nback, True
        elif ndir > 0 and nback == 0 and fanr < 2 * np.pi - 0.01:
            a0, aw, idx, cnt, dr = axis_ang + fanr / 2, 2 * np.pi - fanr, i - ndir, nrest, False
        else:
            a0, aw, idx, cnt, dr = aofs, 2 * np.pi, i - ndir, nrest, False
        step = aw / max(cnt, 1)
        return a0 + (idx + 0.5) * step + (r(i, 23) - 0.5) * step * p["angle_jitter"], dr

    # ---- body: 軸方向に伸びた楕円 + 縁のこぶ ----
    br = p["body_radius"]
    elong = p["body_elong"] * (1 + 0.8 * D)      # 方向性が強いほど本体も軸方向へ伸びる
    ea = br * np.sqrt(elong)
    eb = br / np.sqrt(elong)
    prims.append(("ell", np.zeros(2), AX, ea, eb, 1.0))
    for i in range(p["body_lumps"]):
        a = r(i, 11) * 2 * np.pi
        loc = np.array([np.cos(a) * ea, np.sin(a) * eb]) * (0.75 + 0.25 * r(i, 12))
        c = rot(loc, axis_ang)
        rr = br * p["body_lump_size"] * (1 - p["body_irreg"] + 2 * p["body_irreg"] * r(i, 13))
        prims.append(("ell", c, AX, rr, rr, 1.0))

    # ---- tendrils ----
    path_pts = []   # web 用 (35%..100%)
    for i in range(p["tendrils"]):
        th, directed = pick_angle(i, 21)
        n = np.array([np.cos(th), np.sin(th)])
        side = np.array([-n[1], n[0]])
        L = p["ten_len_min"] + (p["ten_len_max"] - p["ten_len_min"]) * r(i, 25) ** p["ten_len_bias"]
        lr = r(i, 36)
        if lr < p["stub_chance"]:
            L = br * np.sqrt(p["body_elong"]) * (1.05 + 0.35 * r(i, 37))
        elif lr < p["stub_chance"] + p["long_chance"]:
            L *= p["long_scale"] * (0.85 + 0.3 * r(i, 38))
        w0 = p["ten_width_min"] + (p["ten_width_max"] - p["ten_width_min"]) * r(i, 26) ** p["ten_width_bias"]
        pv = pat[i % min(max(int(p["rhythm_period"]), 2), len(pat))]
        Lreg = p["ten_len_min"] + (p["ten_len_max"] - p["ten_len_min"]) * pv
        if pv >= 0.999:
            Lreg = p["ten_len_max"] * max(p["long_scale"] * 0.8, 1.0)
        L += (Lreg - L) * p["length_rhythm"]
        w0 += ((p["ten_width_min"] + (p["ten_width_max"] - p["ten_width_min"]) * pv) - w0) * p["length_rhythm"]
        if directed:
            L *= 1.0 + 0.5 * D
        bsgn = -1.0 if r(0, 7) < 0.5 else 1.0
        brnd = (r(i, 27) - 0.5) * 2 * p["bend"]
        bcoh = bsgn * p["bend"] * (0.5 + 0.5 * r(i, 27))
        bend = brnd + (bcoh - brnd) * p.get("bend_coherence", 0.0)
        wob = p["wobble"] * (0.4 + 0.8 * r(i, 28))
        ph = r(i, 29) * 2 * np.pi
        S = max(int(p["segs"]), 3)
        wn = w0 * p["ten_thin"]
        has_bulb = r(i, 31) < p["bulb_chance"]
        rb_ = (w0 * (p["bulb_min"] + (p["bulb_max"] - p["bulb_min"]) * r(i, 32) ** p["bulb_bias"])
               * p["splash_scale"]) if has_bulb else wn * 0.35
        us = np.linspace(0, 1, S + 1)
        ts = 1 - (1 - us) ** 1.6
        off = L * (bend * ts * ts + wob * np.sin(2 * np.pi * p["waves"] * ts + ph) * ts)
        start = 0.0
        path = n[None] * (start + (L - start) * ts)[:, None] + side[None] * off[:, None]
        rad = wn + (w0 - wn) * (1 - ts) ** p["root_power"] + (rb_ - wn) * ts ** p["bulb_power"]
        rad = np.maximum(rad, 0.001)
        for j in range(S):
            prims.append(("cap", path[j], path[j + 1], rad[j], rad[j + 1], p["root_blend"], i))
        for j in range(S + 1):
            if ts[j] >= 0.35:
                path_pts.append(path[j])
        TENDRILS.append((th, path.copy(), ts.copy(), L, br))
        tip = path[-1]
        tan = path[-1] - path[-2]; tan /= np.linalg.norm(tan)
        if r(i, 33) < p["detach"]:
            # ちぎれ滴の列: 線の延長上に、細長い滴が 1..N 個 (先ほど小さく・間隔あり)
            nb = 1 + int(r(i, 34) * p["breakup_count"] * 0.999)
            rr0 = max(rb_, wn) * p["breakup_size"]
            pos = tip + tan * max(rb_, wn)
            for m in range(nb):
                rr = rr0 * (0.85 ** m) * (0.8 + 0.4 * r(i * 7 + m, 35))
                ln = rr * p["breakup_elong"] * (0.6 + 0.8 * r(i * 7 + m, 39))
                gap = rr * 0.6 + 2.2 * k + p["breakup_gap"] * (0.5 + r(i * 7 + m, 40))
                a = pos + tan * (gap + rr)
                b = a + tan * ln
                # 根元側 (a) を尖らせた涙型。breakup_point 0 = 丸 / 1 = 鋭く尖る
                prims.append(("cap", a, b, rr * (1 - 0.95 * p["breakup_point"]), rr, 0.6))
                pos = b + tan * rr

    # ---- streaks: 軸に沿った長い細線 (途中で切れる) ----
    for i in range(p["streaks"]):
        lat = (r(i, 41) - 0.5) * 2 * br * 0.8
        back = p["streak_len"] * (0.25 + 0.35 * r(i, 42))
        fwd = p["streak_len"] * (0.6 + 0.4 * r(i, 43))
        ang = axis_ang + (r(i, 44) - 0.5) * np.radians(16)
        sd = np.array([np.cos(ang), np.sin(ang)]); sn = np.array([-sd[1], sd[0]])
        S = 10
        w = p["streak_width"] * (0.6 + 0.8 * r(i, 45))
        prev = None
        for j in range(S):
            t0, t1 = j / S, (j + 1) / S
            a = sn * lat + sd * (-back + (back + fwd) * t0)
            b = sn * lat + sd * (-back + (back + fwd) * t1)
            if r(i * 31 + j, 46) < p["streak_breaks"]:
                continue
            ra = w * (0.5 + 0.8 * r(i * 31 + j, 47))
            rb = w * (0.5 + 0.8 * r(i * 31 + j + 1, 47))
            prims.append(("cap", a, b, ra, rb, 0.5))
        endp = sn * lat + sd * fwd
        prims.append(("ell", endp, sd, w * 2.6, w * 1.9, 0.5))

    # ---- droplets: 軸方向に伸びた分布、外向きの涙型 ----
    smalls = []
    for i in range(p["drops"]):
        a = r(i, 51) * 2 * np.pi
        rad = 0.55 + 0.45 * np.sqrt(r(i, 52))
        sx = p["drop_spread"] * (1 + 1.2 * D)
        sy = p["drop_spread"] * (1 - 0.55 * D)
        loc = np.array([np.cos(a) * sx, np.sin(a) * sy]) * rad
        c = rot(loc, axis_ang)
        rr = (p["drop_rmin"] + (p["drop_rmax"] - p["drop_rmin"]) * r(i, 53) ** p["drop_bias"]) * p["splash_scale"]
        fl = c / max(np.linalg.norm(c), 1e-4)
        if r(i, 54) < p["drop_tail_chance"]:
            tl = rr * (0.6 + 2.2 * p["drop_tail"] * r(i, 55))
            prims.append(("cap", c - fl * tl, c, rr * 0.25, rr, 0.6))
        else:
            prims.append(("ell", c, fl, rr, rr, 0.6))
        smalls.append((c, rr))
    return prims, path_pts, smalls


# ---------------------------------------------------------------------------
# SDF evaluation (numpy, same formulas as the VEX)
# ---------------------------------------------------------------------------

def sd_ellipse(gx, gy, c, ax, a, b):
    dx, dy = gx - c[0], gy - c[1]
    u = dx * ax[0] + dy * ax[1]
    v = -dx * ax[1] + dy * ax[0]
    return (np.sqrt((u / a) ** 2 + (v / b) ** 2) - 1) * min(a, b)


def sd_ucap(gx, gy, A, B, r1, r2):
    ba = B - A
    h = np.linalg.norm(ba)
    dxa, dya = gx - A[0], gy - A[1]
    if h < 1e-5 or h <= abs(r1 - r2):
        d1 = np.sqrt(dxa ** 2 + dya ** 2) - r1
        d2 = np.sqrt((gx - B[0]) ** 2 + (gy - B[1]) ** 2) - r2
        return np.minimum(d1, d2)
    d = ba / h
    qy = dxa * d[0] + dya * d[1]
    qx = np.abs(-dxa * d[1] + dya * d[0])
    bb = (r1 - r2) / h
    aa = np.sqrt(1 - bb * bb)
    kk = qx * (-bb) + qy * aa
    out = qx * aa + qy * bb - r1
    m1 = kk < 0
    out = np.where(m1, np.sqrt(qx ** 2 + qy ** 2) - r1, out)
    m2 = kk > aa * h
    out = np.where(m2, np.sqrt(qx ** 2 + (qy - h) ** 2) - r2, out)
    return out


def smin(a, b, k):
    if k <= 1e-6:
        return np.minimum(a, b)
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def field(prims, gx, gy, p, extra=()):
    d = np.full_like(gx, 1e3)
    k = p["smooth"]
    dg = None; cg = None; kg = 0.0
    for pr in list(prims) + list(extra):
        grp = pr[6] if len(pr) > 6 else None
        if grp != cg:
            if dg is not None:
                d = smin(d, dg, kg)
            dg = None; cg = grp
        if pr[0] == "ell":
            c, ax, a, b, ks = pr[1:6]
            di = sd_ellipse(gx, gy, c, ax, a, b)
        else:
            A, B, r1, r2, ks = pr[1:6]
            di = sd_ucap(gx, gy, np.asarray(A), np.asarray(B), r1, r2)
        if grp is None:
            d = smin(d, di, k * ks)
        else:
            dg = di if dg is None else np.minimum(dg, di)
            kg = k * ks
    if dg is not None:
        d = smin(d, dg, kg)
    return d


# ===========================================================================
# 膜 (隣り合う飛沫線の間の水かき + ボロノイの穴)
# ===========================================================================

WEB_DEFAULT = dict(web_amount=0.6, web_in=0.25, web_out=0.7, web_sag=0.35, web_max_gap=1.6,
         web_cell=0.32, web_size_var=0.5, web_width=0.016, web_pinch=0.5, web_node=1.8)


def at(path, ts, t):
    """経路上で パラメータ t の位置 (ts は単調増加)"""
    return np.array([np.interp(t, ts, path[:, 0]), np.interp(t, ts, path[:, 1])])


def web_caps(p, w):
    rng = np.random.default_rng(int(p["seed"]) + 4321)
    T = sorted(TENDRILS, key=lambda x: np.mod(x[0], 2 * np.pi))
    if len(T) < 2:
        return []
    polys = []
    for i in range(len(T)):
        a, b = T[i], T[(i + 1) % len(T)]
        gap = np.mod(b[0] - a[0], 2 * np.pi)
        if gap > np.pi * 0.9 or rng.uniform() >= w["web_amount"]:
            continue
        # 本体の縁 (t = 本体半径 / 長さ) から外側へ。短い突起は相手にしない
        def span(tr):
            L, br = tr[3], tr[4]
            tb = min(br / max(L, 1e-6), 0.95)
            return tb * 0.85, tb + (1 - tb) * w["web_out"], L > br * 1.4
        ai, ao, aok = span(a)
        bi, bo, bok = span(b)
        if not (aok and bok):
            continue
        A0, A1 = at(a[1], a[2], ai), at(a[1], a[2], ao)
        B0, B1 = at(b[1], b[2], bi), at(b[1], b[2], bo)
        if np.linalg.norm(A1 - B1) > w["web_max_gap"]:
            continue
        # 外縁: A1 -> B1 を内側 (中心方向) へたわませた弧
        arc = []
        M = (A1 + B1) / 2
        inward = -M / max(np.linalg.norm(M), 1e-6)
        sag = w["web_sag"] * np.linalg.norm(A1 - B1)
        for u in np.linspace(0, 1, 9):
            q = A1 + (B1 - A1) * u + inward * sag * 4 * u * (1 - u)
            arc.append(q)
        # 両側も飛沫線に沿わせる
        sideA = [at(a[1], a[2], t) for t in np.linspace(ai, ao, 6)]
        sideB = [at(b[1], b[2], t) for t in np.linspace(bo, bi, 6)]
        poly = Polygon(sideA + arc[1:-1] + sideB)
        if poly.is_valid and poly.area > 1e-4:
            polys.append((poly, 2 ** ((rng.uniform() - 0.5) * 4 * w["web_size_var"])))
    if not polys:
        return []
    out = []
    ww, pin = w["web_width"], w["web_pinch"]
    edges = set()
    for poly, dens in polys:
        n = rng.poisson(poly.area * dens / w["web_cell"] ** 2)
        minx, miny, maxx, maxy = poly.bounds
        sites = []
        tries = 0
        while len(sites) < n and tries < n * 60:
            q = rng.uniform([minx, miny], [maxx, maxy]); tries += 1
            if poly.contains(Point(q)):
                sites.append(q)
        cells = []
        if len(sites) >= 2:
            far = np.array([[-50, -50], [50, -50], [50, 50], [-50, 50]])
            vor = Voronoi(np.vstack([np.array(sites), far]))
            for k in range(len(sites)):
                reg = vor.regions[vor.point_region[k]]
                if not reg or -1 in reg:
                    continue
                c = Polygon(vor.vertices[reg]).intersection(poly)
                for g in (c.geoms if hasattr(c, "geoms") else [c]):
                    if isinstance(g, Polygon) and not g.is_empty:
                        cells.append(g)
        else:
            cells = [poly]
        for g in cells:
            cs = [(round(x, 5), round(y, 5)) for x, y in g.exterior.coords]
            for a_, b_ in zip(cs[:-1], cs[1:]):
                if a_ != b_:
                    edges.add(tuple(sorted((a_, b_))))
    k = max(p["smooth"], 1e-6)
    wvar, wbias = w.get("web_width_rand", 0.0), w.get("web_width_bias", 1.8)
    for a_, b_ in edges:
        A, B = np.array(a_), np.array(b_); M = (A + B) / 2
        u = np.random.default_rng([abs(int(M[0] * 1e4)), abs(int(M[1] * 1e4)), int(p["seed"])]).uniform()
        m = (1 - 0.9 * wvar) + 1.9 * wvar * u ** wbias
        out.append((A, M, ww * m, ww * m * pin))
        out.append((B, M, ww * m, ww * m * pin))
    return out
    # --- v2: 点ごとの太さ / 筋どうしは min / 交点 (次数 3 以上) だけ丸く ---
    def mw(P):
        u = np.random.default_rng([abs(int(P[0] * 1e4)), abs(int(P[1] * 1e4)), int(p["seed"]) + 9]).uniform()
        return ww * ((1 - 0.9 * wvar) + 1.9 * wvar * u ** wbias)
    deg = {}
    for a_, b_ in edges:
        deg[a_] = deg.get(a_, 0) + 1; deg[b_] = deg.get(b_, 0) + 1
    G = "web"   # 同じグループ = min でまとめる
    pin_e = pin + (1 - pin) * sm
    for a_, b_ in edges:
        A, B = np.array(a_), np.array(b_); M = (A + B) / 2
        wa, wb = mw(A), mw(B)
        wm = min(wa, wb) * pin_e
        out.append(("cap", A, M, wa, wm, wk / k, G))
        out.append(("cap", B, M, wb, wm, wk / k, G))
    for v, dg in deg.items():
        if dg >= 3:
            r = mw(np.array(v)) * w["web_node"] * 0.75
            out.append(("ell", np.array(v), np.array([1.0, 0.0]), r, r, wk / k, G + "j"))
    return out


# ===========================================================================
# 実行: 揺らぎ (First -> Current) 0.2 / 0.5 / 0.8 x 4 シード を、膜つきで AA マスクとして描く
# ===========================================================================

def _load_presets():
    """build_houdini.py の PRESETS を読む (hou なしでも import できるようにしてある)"""
    import importlib.util, os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_houdini.py")
    spec = importlib.util.spec_from_file_location("build_houdini", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PRESETS


INTS = {"tendrils", "segs", "body_lumps", "breakup_count", "drops", "streaks", "rhythm_period"}

# Houdini の CTRL 初期値に合わせた膜の設定
WEB = dict(WEB_DEFAULT, web_amount=0.8, web_out=0.85, web_sag=0.22, web_cell=0.16, web_size_var=0.6,
           web_width=0.014, web_pinch=0.5, web_width_rand=0.5, web_width_bias=1.8, web_max_gap=2.0)
WEB_FILLET = 0.025   # 膜同士のつなぎの R
WEB_JOIN = 0.025     # 膜と本体・飛沫線のつなぎの R


def blend(presets, t, a="first", b="goo"):
    out = {}
    for k in presets[a]:
        v = presets[a][k] + (presets[b][k] - presets[a][k]) * t
        out[k] = int(round(v)) if k in INTS else v
    return out


def sdf_tile(p, gx, gy, web=True):
    prims, _, _ = generate(p)
    d = field(prims, gx, gy, p)
    if web:
        dw = np.full_like(gx, 1e3)
        for A, B, r1, r2 in web_caps(p, WEB):
            dw = smin(dw, sd_ucap(gx, gy, np.asarray(A), np.asarray(B), r1, r2), WEB_FILLET)
        d = smin(d, dw, WEB_JOIN)
    return d


def main(seed0=1, out="preview.png", res=520, domain=7.2):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    presets = _load_presets()
    px = domain / res
    c = (np.arange(res) + 0.5) * px - domain / 2
    gx, gy = np.meshgrid(c, c)
    ts = [0.2, 0.5, 0.8]
    seeds = [seed0 + i for i in range(4)]
    fig, axs = plt.subplots(len(ts), len(seeds), figsize=(len(seeds) * 3.0, len(ts) * 3.1), facecolor="#111")
    for r, t in enumerate(ts):
        for cidx, s in enumerate(seeds):
            p = dict(P)
            p.update(blend(presets, t))
            p["seed"] = s
            d = sdf_tile(p, gx, gy)
            alpha = np.clip(0.5 - d / px, 0, 1)          # Houdini の aa_mask と同じ式
            ax = axs[r, cidx]
            ax.imshow(alpha[::-1], cmap="gray", vmin=0, vmax=1, interpolation="bilinear")
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_visible(False)
            ax.set_title("yuragi %.1f / seed %d" % (t, s), color="#bbb", fontsize=9, pad=2)
    fig.tight_layout()
    fig.savefig(out, dpi=100, facecolor=fig.get_facecolor())
    print("saved", out)


if __name__ == "__main__":
    import sys
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
