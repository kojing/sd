# -*- coding: utf-8 -*-
"""
build_houdini.py  -  Splatoon風 2Dインク (SDF版 / Houdini)

使い方 (Houdini の Python Shell):
    import sys, importlib; sys.path.append(r"<sd を clone した場所>/expressions/ink_splat")
    import build_houdini as isd; importlib.reload(isd); isd.build()

構成 (/obj/ink_splat_sdf の中):
    CTRL            全パラメータ
    gen             Attribute Wrangle (Detail)  SDFの部品を点として並べる
                      type 0 = 楕円 / 1 = 太さの変わるカプセル / -1 = 膜のソース点
    web_*           標準ノード: Triangulate 2D -> Voronoi Fracture -> Convert Line  (膜の筋)
    volume          3ボクセル厚の薄いボリューム
    ink_sdf         Volume Wrangle  部品を smooth-min でつないだ 2D SDF
    to_polygons ... Convert Volume -> 上面だけ残す -> 平面化 -> 1枚のポリゴン
    For-Each        コンタクトシート (seed + iteration)
"""

try:
    import hou
except ImportError:      # preview_numpy.py から PRESETS を読むときなど (Houdini 外)
    hou = None

HS = hou.exprLanguage.Hscript if hou is not None else None


# ---------------------------------------------------------------------------
# VEX
# ---------------------------------------------------------------------------

GEN_VEX = r'''
// ===== 乱数・補助 =====
float R(int s; int i; int k) {
    return rand(set(s * 0.6180339 + 0.123, i * 1.3247 + 0.456, k * 0.7548 + 0.789));
}
vector rot2(vector v; float a) {
    return set(v.x * cos(a) - v.y * sin(a), v.x * sin(a) + v.y * cos(a), 0);
}
// 楕円: 中心 c / 長軸方向 ax / 半径 a(軸方向) b(直交)
int add_ell(vector c; vector ax; float a; float b; float kk) {
    int p = addpoint(0, c);
    setpointattrib(0, "type", p, 0);
    setpointattrib(0, "pb", p, c);
    setpointattrib(0, "ax", p, ax);
    setpointattrib(0, "ra", p, a);
    setpointattrib(0, "rb", p, b);
    setpointattrib(0, "kk", p, kk);
    setpointattrib(0, "bc", p, c);
    setpointattrib(0, "br", p, max(a, b));
    return p;
}
// 太さの変わるカプセル: 点 A (半径 r1) -> 点 B (半径 r2)
int add_cap(vector A; vector B; float r1; float r2; float kk) {
    int p = addpoint(0, A);
    setpointattrib(0, "type", p, 1);
    setpointattrib(0, "pb", p, B);
    setpointattrib(0, "ax", p, {1, 0, 0});
    setpointattrib(0, "ra", p, r1);
    setpointattrib(0, "rb", p, r2);
    setpointattrib(0, "kk", p, kk);
    setpointattrib(0, "bc", p, (A + B) * 0.5);
    setpointattrib(0, "br", p, length(B - A) * 0.5 + max(r1, r2));
    return p;
}

// 飛沫線 b 本目の経路 (P[base .. base+cnt-1], T は 0..1 の単調増加) 上で t の位置
vector path_at(vector P[]; float T[]; int base; int cnt; float t) {
    for (int j = 0; j < cnt - 1; j++) {
        float t0 = T[base + j];
        float t1 = T[base + j + 1];
        if (t <= t1 || j == cnt - 2) {
            float u = clamp((t - t0) / max(t1 - t0, 0.000001), 0.0, 1.0);
            return P[base + j] + (P[base + j + 1] - P[base + j]) * u;
        }
    }
    return P[base];
}

addpointattrib(0, "type", 0);
addprimattrib(0, "web_region", 0);
addprimattrib(0, "density", 1.0);
addpointattrib(0, "pb", {0, 0, 0});
addpointattrib(0, "ax", {1, 0, 0});
addpointattrib(0, "ra", 0.0);
addpointattrib(0, "rb", 0.0);
addpointattrib(0, "kk", 0.0);
addpointattrib(0, "grp", -1);   // >= 0: 同じ番号の部品は min で1本にまとめてから、本体と smin
addpointattrib(0, "bc", {0, 0, 0});
addpointattrib(0, "br", 0.0);

// ===== パラメータ =====
int seed = chi("../CTRL/seed");
int it = 0;
if (hasdetailattrib(1, "iteration"))
    it = detail(1, "iteration");
// Explore: 2つのプリセットの間を t で補間 (Sweep 時は シートの列 = t 0..1 / 行 = seed)
int   ex_on = chi("../CTRL/explore_on");
int   ex_a  = chi("../CTRL/explore_from");
int   ex_b  = chi("../CTRL/explore_to");
float ex_t  = chf("../CTRL/explore_t");
if (ex_on && chi("../CTRL/explore_sweep")) {
    int cols = max(chi("../CTRL/cols"), 1);
    ex_t = (it % cols) / float(max(cols - 1, 1));
    seed += it / cols;
} else {
    seed += it;
}
//@@EXPLORE_PARMS@@

float D      = chf("../CTRL/directionality");
float fb     = chf("../CTRL/forward_bias");
float axis   = radians(chf("../CTRL/dir_angle") + (R(seed, 0, 1) - 0.5) * 2 * chf("../CTRL/dir_rand"));
vector AX    = set(cos(axis), sin(axis), 0);
float k      = chf("../CTRL/smooth");
float splash = chf("../CTRL/splash_scale");

// ===== 本体: 軸方向に伸びた楕円 + 縁のこぶ =====
float br    = chf("../CTRL/body_radius");
float elong = chf("../CTRL/body_elong") * (1 + 0.8 * D);
float ea    = br * sqrt(elong);
float eb    = br / sqrt(elong);
add_ell({0, 0, 0}, AX, ea, eb, k);

int   nl  = chi("../CTRL/body_lumps");
float irr = chf("../CTRL/body_irreg");
for (int i = 0; i < nl; i++) {
    float a = R(seed, i, 11) * 2 * PI;
    vector loc = set(cos(a) * ea, sin(a) * eb, 0) * (0.75 + 0.25 * R(seed, i, 12));
    float rr = br * chf("../CTRL/body_lump_size") * (1 - irr + 2 * irr * R(seed, i, 13));
    add_ell(rot2(loc, axis), AX, rr, rr, k);
}

// ===== 飛沫線 =====
int   nt     = chi("../CTRL/tendrils");
int   S      = max(chi("../CTRL/segs"), 3);
float lmin   = chf("../CTRL/ten_len_min");
float lmax   = chf("../CTRL/ten_len_max");
float lbias  = chf("../CTRL/ten_len_bias");
float lgch   = chf("../CTRL/long_chance");
float lgsc   = chf("../CTRL/long_scale");
float stch   = chf("../CTRL/stub_chance");
float twmin  = chf("../CTRL/ten_width_min");
float twmax  = chf("../CTRL/ten_width_max");
float twbias = chf("../CTRL/ten_width_bias");
float rblend = chf("../CTRL/root_blend");
float thin   = chf("../CTRL/ten_thin");
float rootp  = max(chf("../CTRL/root_power"), 0.1);
float bulbp  = max(chf("../CTRL/bulb_power"), 0.1);
float bmin   = chf("../CTRL/bulb_min");
float bmax   = chf("../CTRL/bulb_max");
float bbias  = chf("../CTRL/bulb_bias");
float bch    = chf("../CTRL/bulb_chance");
float wobamt = chf("../CTRL/wobble");
float waves  = chf("../CTRL/waves");
float bendam = chf("../CTRL/bend");
float detch  = chf("../CTRL/detach");
float dtail  = chf("../CTRL/drop_tail");

// 規則性: 角度を等間隔へ寄せる / 長さ・太さを周期パターンへ寄せる
float ajit   = chf("../CTRL/angle_jitter");
// 線の割り振り: 前方の扇 nfwd 本 / 後方の扇 nback 本 / 残り nrest 本 (残りの円周)
float fanr   = min(radians(chf("../CTRL/fan_angle")), 2 * PI);
int   ndir   = int(floor(nt * D + 0.5));
int   nfwd   = int(floor(ndir * fb + 0.5));
int   nback  = ndir - nfwd;
int   nrest  = nt - ndir;
float rhy    = chf("../CTRL/length_rhythm");
int   rper   = max(chi("../CTRL/rhythm_period"), 2);
float pat[]  = {1.0, 0.2, 0.55, 0.3, 0.75, 0.15};
float aofs   = R(seed, 0, 9) * 2 * PI;

vector webpts[];
float  tang[];     // 各飛沫線の角度
float  tlen[];     // 長さ
vector tpath[];    // 経路 (S+1 点ずつ連結)
float  tts[];
for (int i = 0; i < nt; i++) {
    // 方向: 各グループの角度範囲を等分した位置に置き、Angle Jitter でずらす
    //   前方の扇 / 後方の扇 / 残り (前方の扇の外側。後方もあるときや方向性0のときは全周)
    float a0;
    float aw;
    int   idx;
    int   cnt;
    int   directed = 0;
    if (i < nfwd) {
        a0 = axis - fanr * 0.5;  aw = fanr;  idx = i;  cnt = nfwd;  directed = 1;
    } else if (i < ndir) {
        a0 = axis + PI - fanr * 0.5;  aw = fanr;  idx = i - nfwd;  cnt = nback;  directed = 1;
    } else if (ndir > 0 && nback == 0 && fanr < 2 * PI - 0.01) {
        a0 = axis + fanr * 0.5;  aw = 2 * PI - fanr;  idx = i - ndir;  cnt = nrest;
    } else {
        a0 = aofs;  aw = 2 * PI;  idx = i - ndir;  cnt = nrest;
    }
    float step = aw / max(cnt, 1);
    float th = a0 + (idx + 0.5) * step + (R(seed, i, 23) - 0.5) * step * ajit;
    vector n    = set(cos(th), sin(th), 0);
    vector side = set(-n.y, n.x, 0);
    // 長さのメリハリ: 短い突起 / ふつう (bias で短め寄り) / ときどき長い線
    float L = lmin + (lmax - lmin) * pow(R(seed, i, 25), lbias);
    float lr = R(seed, i, 36);
    if (lr < stch) {
        L = br * sqrt(chf("../CTRL/body_elong")) * (1.05 + 0.35 * R(seed, i, 37));
    } else if (lr < stch + lgch) {
        L *= lgsc * (0.85 + 0.3 * R(seed, i, 38));
    }
    // 根本の太さ: Min..Max、bias > 1 で細い線が多くなる
    float w0   = twmin + (twmax - twmin) * pow(R(seed, i, 26), twbias);
    // 周期パターン (長 -> 短 -> 中 ...) へ寄せる。山の線は Long Line Scale ぶん長く
    float pv   = pat[i % min(rper, len(pat))];
    float Lreg = lmin + (lmax - lmin) * pv;
    if (pv >= 0.999) Lreg = lmax * max(lgsc * 0.8, 1.0);
    L  = L  + (Lreg - L) * rhy;
    w0 = w0 + ((twmin + (twmax - twmin) * pv) - w0) * rhy;
    if (directed) L *= 1.0 + 0.5 * D;
    // 曲がり: Bend Coherence が高いほど全部の線が同じ回転方向に曲がる (流れが出る)
    float bsgn = 1.0;
    if (R(seed, 0, 7) < 0.5) bsgn = -1.0;
    float brnd = (R(seed, i, 27) - 0.5) * 2 * bendam;
    float bcoh = bsgn * bendam * (0.5 + 0.5 * R(seed, i, 27));
    float bend = brnd + (bcoh - brnd) * chf("../CTRL/bend_coherence");
    float wob  = wobamt * (0.4 + 0.8 * R(seed, i, 28));
    float ph   = R(seed, i, 29) * 2 * PI;
    float st   = 0.0;          // 本体の中心から出す (本体と自然に溶け合う)

    // 先端の玉の大きさ (玉なしは尖る)
    float wn = w0 * thin;
    int hasb = 0;
    if (R(seed, i, 31) < bch) hasb = 1;
    float rtip = wn * 0.35;
    // 玉: 根本の太さ x (Min..Max)。bias > 1 で小さい玉 (ほぼ見えない) が多くなる
    if (hasb) rtip = w0 * (bmin + (bmax - bmin) * pow(R(seed, i, 32), bbias)) * splash;

    // 経路 (揺らぎ + 曲がり。根本はずらさない)
    //   t は先端側ほど細かく刻む (玉へのべき乗の膨らみをなめらかに)
    vector path[];
    float  ts[];
    resize(path, S + 1);
    resize(ts, S + 1);
    for (int j = 0; j <= S; j++) {
        float u = float(j) / S;
        float t = 1.0 - pow(1.0 - u, 1.6);
        float off = L * (bend * t * t + wob * sin(2 * PI * waves * t + ph) * t);
        path[j] = n * (st + (L - st) * t) + side * off;
        ts[j] = t;
        if (t >= 0.35) append(webpts, path[j]);
    }
    // 太さ: 根本と玉が太く、中ほどが一番細い
    //   r(t) = wn + (w0-wn)*(1-t)^rootp + (rtip-wn)*t^bulbp
    for (int j = 0; j < S; j++) {
        float r0 = wn + (w0 - wn) * pow(1.0 - ts[j], rootp) + (rtip - wn) * pow(ts[j], bulbp);
        float r1 = wn + (w0 - wn) * pow(1.0 - ts[j + 1], rootp) + (rtip - wn) * pow(ts[j + 1], bulbp);
        int pp = add_cap(path[j], path[j + 1], max(r0, 0.001), max(r1, 0.001), k * rblend);
        setpointattrib(0, "grp", pp, i);
    }
    append(tang, th);
    append(tlen, L);
    for (int j = 0; j <= S; j++) {
        append(tpath, path[j]);
        append(tts, ts[j]);
    }
    vector tip = path[S];
    vector tg  = normalize(path[S] - path[S - 1]);

    // ちぎれ滴の列: 線の延長上に 1..N 個。先ほど小さく、間隔をあけ、根元側が尖った涙型
    if (R(seed, i, 33) < detch) {
        int   nb   = 1 + int(R(seed, i, 34) * chi("../CTRL/breakup_count") * 0.999);
        float rr0  = max(rtip, wn) * chf("../CTRL/breakup_size");
        float bel  = chf("../CTRL/breakup_elong");
        float bgap = chf("../CTRL/breakup_gap");
        float bpt  = chf("../CTRL/breakup_point");
        vector pos = tip + tg * max(rtip, wn);
        for (int m = 0; m < nb; m++) {
            float rr  = rr0 * pow(0.85, m) * (0.8 + 0.4 * R(seed, i * 7 + m, 35));
            float ln  = rr * bel * (0.6 + 0.8 * R(seed, i * 7 + m, 39));
            float gp  = rr * 0.6 + 2.2 * k + bgap * (0.5 + R(seed, i * 7 + m, 40));
            vector a  = pos + tg * (gp + rr);
            vector b  = a + tg * ln;
            add_cap(a, b, rr * (1.0 - 0.95 * bpt), rr, k * 0.6);
            pos = b + tg * rr;
        }
    }
}

// ===== 長い細線 (軸に沿って本体を貫く。途中で切れる) =====
int   ns     = chi("../CTRL/streaks");
float slen   = chf("../CTRL/streak_len");
float sw     = chf("../CTRL/streak_width");
float sbreak = chf("../CTRL/streak_breaks");
for (int i = 0; i < ns; i++) {
    float lat  = (R(seed, i, 41) - 0.5) * 2 * br * 0.8;
    float back = slen * (0.25 + 0.35 * R(seed, i, 42));
    float fwd  = slen * (0.6 + 0.4 * R(seed, i, 43));
    float ang  = axis + (R(seed, i, 44) - 0.5) * radians(16.0);
    vector sdir = set(cos(ang), sin(ang), 0);
    vector snrm = set(-sdir.y, sdir.x, 0);
    float w = sw * (0.6 + 0.8 * R(seed, i, 45));
    for (int j = 0; j < 10; j++) {
        if (R(seed, i * 31 + j, 46) < sbreak) continue;
        float t0 = j / 10.0;
        float t1 = (j + 1) / 10.0;
        vector a = snrm * lat + sdir * (-back + (back + fwd) * t0);
        vector b = snrm * lat + sdir * (-back + (back + fwd) * t1);
        add_cap(a, b, w * (0.5 + 0.8 * R(seed, i * 31 + j, 47)),
                      w * (0.5 + 0.8 * R(seed, i * 31 + j + 1, 47)), k * 0.5);
    }
    add_ell(snrm * lat + sdir * fwd, sdir, w * 2.6, w * 1.9, k * 0.5);
}

// ===== 飛沫 (軸方向に伸びた分布 / 外向きの涙型) =====
int   nd     = chi("../CTRL/drops");
float spread = chf("../CTRL/drop_spread");
float rmin   = chf("../CTRL/drop_rmin");
float rmax   = chf("../CTRL/drop_rmax");
float sbias  = chf("../CTRL/drop_bias");
float tch    = chf("../CTRL/drop_tail_chance");
vector smallc[];
float  smallr[];
for (int i = 0; i < nd; i++) {
    float a   = R(seed, i, 51) * 2 * PI;
    float rad = 0.55 + 0.45 * sqrt(R(seed, i, 52));
    float sx  = spread * (1 + 1.2 * D);
    float sy  = spread * (1 - 0.55 * D);
    vector c  = rot2(set(cos(a) * sx, sin(a) * sy, 0) * rad, axis);
    float rr  = (rmin + (rmax - rmin) * pow(R(seed, i, 53), sbias)) * splash;
    vector fl = c / max(length(c), 0.0001);
    if (R(seed, i, 54) < tch) {
        float tl = rr * (0.6 + 2.2 * dtail * R(seed, i, 55));
        add_cap(c - fl * tl, c, rr * 0.25, rr, k * 0.6);
    } else {
        add_ell(c, fl, rr, rr, k * 0.6);
    }
    append(smallc, c);
    append(smallr, rr);
}

// ===== 膜 (Web) =====
//   隣り合う飛沫線の間に 水かき状の領域ポリゴン (type -2 の点 / prim web_region = 1) を作る。
//   両側は飛沫線に沿い (本体の縁 -> 膜の深さ)、外縁は中心側へたわむ弧 (張力)。
//   穴は Voronoi 側の標準ノードで開ける。
//   小さい飛沫 -> 最寄りの飛沫線の点へ、中央がくびれた筋 (小さいほど細く・つながりにくい)
float wpinch = chf("../CTRL/web_pinch");
float wwid   = chf("../CTRL/web_width");
float wk     = chf("../CTRL/web_join");      // 膜と本体・飛沫線のつなぎの R
if (chi("../CTRL/web_enable")) {
    int   SP   = S + 1;
    float wout = chf("../CTRL/web_out");
    float wsag = chf("../CTRL/web_sag");
    float wamt = chf("../CTRL/web_amount");
    float wmax = chf("../CTRL/web_max_edge");
    float svar = chf("../CTRL/web_size_var");
    int   ntd  = len(tang);
    float angn[];
    resize(angn, ntd);
    for (int q = 0; q < ntd; q++)
        angn[q] = tang[q] - 2 * PI * floor(tang[q] / (2 * PI));
    int ord[] = argsort(angn);
    for (int q = 0; q < ntd && ntd >= 2; q++) {
        int ia = ord[q];
        int ib = ord[(q + 1) % ntd];
        float gap = angn[ib] - angn[ia];
        if (gap < 0) gap += 2 * PI;
        if (gap > 0.9 * PI) continue;
        if (R(seed, q, 71) >= wamt) continue;
        if (tlen[ia] <= br * 1.4 || tlen[ib] <= br * 1.4) continue;
        float tba = min(br / tlen[ia], 0.95);
        float tbb = min(br / tlen[ib], 0.95);
        float ai = tba * 0.85;
        float ao = tba + (1 - tba) * wout;
        float bi = tbb * 0.85;
        float bo = tbb + (1 - tbb) * wout;
        vector A1 = path_at(tpath, tts, ia * SP, SP, ao);
        vector B1 = path_at(tpath, tts, ib * SP, SP, bo);
        if (length(A1 - B1) > wmax) continue;
        int pts[];
        for (int j = 0; j < 6; j++)
            append(pts, addpoint(0, path_at(tpath, tts, ia * SP, SP, ai + (ao - ai) * j / 5.0)));
        vector M   = (A1 + B1) * 0.5;
        vector inw = -normalize(M);
        float  sag = wsag * length(A1 - B1);
        for (int j = 1; j < 8; j++) {
            float u = j / 8.0;
            append(pts, addpoint(0, A1 + (B1 - A1) * u + inw * sag * 4 * u * (1 - u)));
        }
        for (int j = 0; j < 6; j++)
            append(pts, addpoint(0, path_at(tpath, tts, ib * SP, SP, bo + (bi - bo) * j / 5.0)));
        for (int j = 0; j < len(pts); j++)
            setpointattrib(0, "type", pts[j], -2);
        int pr = addprim(0, "poly", pts);
        setprimattrib(0, "web_region", pr, 1);
        setprimattrib(0, "density", pr, pow(2.0, (R(seed, q, 72) - 0.5) * 4 * svar));
    }
    float ref  = max(chf("../CTRL/web_small_ref"), 0.0001);
    float fall = chf("../CTRL/web_small_falloff");
    float amt  = chf("../CTRL/web_amount");
    float maxe = chf("../CTRL/web_max_edge");
    for (int i = 0; i < len(smallc); i++) {
        if (len(webpts) == 0) break;
        float f = pow(min(smallr[i] / ref, 1.0), fall);
        if (R(seed, i, 61) >= amt * f) continue;
        int best = 0;
        float bd = 1e9;
        for (int j = 0; j < len(webpts); j++) {
            float dd = length(webpts[j] - smallc[i]);
            if (dd < bd) { bd = dd; best = j; }
        }
        if (bd >= maxe || bd <= smallr[i] * 1.2) continue;
        float w = wwid * f;
        vector M = (smallc[i] + webpts[best]) * 0.5;
        add_cap(smallc[i], M, w, w * wpinch, wk);
        add_cap(webpts[best], M, w, w * wpinch, wk);
    }
}

// ===== SDF 側に渡す値 =====
setdetailattrib(0, "seed", seed);
setdetailattrib(0, "edge_amp", chf("../CTRL/edge_amp"));
setdetailattrib(0, "edge_freq", chf("../CTRL/edge_freq"));
setdetailattrib(0, "web_k", wk);
setdetailattrib(0, "web_w", wwid);
setdetailattrib(0, "web_pinch", wpinch);
'''

SDF_VEX = r'''
// 入力: 0 = ボリューム(density) / 1 = gen の部品 / 2 = 膜の筋 (2点の線分)
float smin(float a; float b; float k) {
    if (k <= 0.000001) return min(a, b);
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return b + (a - b) * h - k * h * (1.0 - h);
}
float sd_ell(vector q; vector c; vector ax; float a; float b) {
    float dx = q.x - c.x;
    float dy = q.y - c.y;
    float u = dx * ax.x + dy * ax.y;
    float v = -dx * ax.y + dy * ax.x;
    return (sqrt((u / a) * (u / a) + (v / b) * (v / b)) - 1.0) * min(a, b);
}
// 太さの変わるカプセル (Inigo Quilez の uneven capsule を任意の2点向けに)
float sd_ucap(vector q; vector A; vector B; float r1; float r2) {
    float bx = B.x - A.x;
    float by = B.y - A.y;
    float h  = sqrt(bx * bx + by * by);
    float px = q.x - A.x;
    float py = q.y - A.y;
    if (h < 0.00001 || h <= abs(r1 - r2)) {
        float d1 = sqrt(px * px + py * py) - r1;
        float d2 = sqrt((q.x - B.x) * (q.x - B.x) + (q.y - B.y) * (q.y - B.y)) - r2;
        return min(d1, d2);
    }
    float dx = bx / h;
    float dy = by / h;
    float qy = px * dx + py * dy;
    float qx = abs(-px * dy + py * dx);
    float bb = (r1 - r2) / h;
    float aa = sqrt(1.0 - bb * bb);
    float kk = -qx * bb + qy * aa;
    if (kk < 0.0) return sqrt(qx * qx + qy * qy) - r1;
    if (kk > aa * h) return sqrt(qx * qx + (qy - h) * (qy - h)) - r2;
    return qx * aa + qy * bb - r1;
}

vector q = set(@P.x, @P.y, 0);
float d = 1000.0;

// --- 部品 ---
//   grp >= 0 の部品 (飛沫線の区切り) は、まず同じ grp 同士を min で1本にまとめ、
//   まとまった1本を本体などと smin でつなぐ (線の途中がでこぼこに膨らまない)
int n = npoints(1);
float dg = 1000.0;
int   cg = -1;
float kg = 0.0;
for (int i = 0; i < n; i++) {
    int t = point(1, "type", i);
    if (t < 0) continue;
    int g = point(1, "grp", i);
    if (g != cg) {
        if (cg >= 0) d = smin(d, dg, kg);
        dg = 1000.0;
        cg = g;
    }
    float kk = point(1, "kk", i);
    if (g >= 0) kg = kk;
    vector bc = point(1, "bc", i);
    float br = point(1, "br", i);
    // この部品が結果を変えうるときだけ計算する (高速化)
    float lb = length(q - set(bc.x, bc.y, 0)) - br;
    if (lb > d + kk) continue;
    if (g >= 0 && lb > dg) continue;
    vector A = point(1, "P", i);
    vector B = point(1, "pb", i);
    float ra = point(1, "ra", i);
    float rb = point(1, "rb", i);
    float di;
    if (t == 0) {
        vector ax = point(1, "ax", i);
        di = sd_ell(q, A, ax, ra, rb);
    } else {
        di = sd_ucap(q, A, B, ra, rb);
    }
    if (g >= 0) dg = min(dg, di);
    else        d = smin(d, di, kk);
}
if (cg >= 0) d = smin(d, dg, kg);

// --- 膜の筋: 両端 -> 中央へ細る (中央のくびれ = 張力)、交点は smin で丸く太る ---
float wk = detail(1, "web_k");                // 膜と本体・飛沫線のつなぎの R
float kf = chf("../CTRL/web_fillet");         // 膜同士 (筋と筋) のつなぎの R
float ww = detail(1, "web_w");
float wp = detail(1, "web_pinch");
// 筋ごとの太さのばらつき: 倍率 = (1 - 0.9*ばらつき) .. (1 + ばらつき)、偏り > 1 で細い筋が多い
float wvar  = chf("../CTRL/web_width_rand");
float wbias = max(chf("../CTRL/web_width_bias"), 0.01);
int   wseed = detail(1, "seed");
// 筋どうしを kf でまとめた dweb を作り、最後に本体などと wk でつなぐ
float dweb = 1000.0;
int ne = nprimitives(2);
for (int e = 0; e < ne; e++) {
    int pts[] = primpoints(2, e);
    if (len(pts) < 2) continue;
    vector A = point(2, "P", pts[0]);
    vector B = point(2, "P", pts[1]);
    A.z = 0;
    B.z = 0;
    vector M = (A + B) * 0.5;
    // 乱数は筋の中点の位置から (処理順が変わっても同じ筋は同じ太さ)
    float u  = rand(set(M.x * 17.13 + wseed * 0.37, M.y * 11.71 - wseed * 0.53, 7.7));
    float m  = (1.0 - 0.9 * wvar) + (1.9 * wvar) * pow(u, wbias);
    float we = ww * m;
    float lb = length(q - M) - length(B - A) * 0.5 - we;
    if (lb > min(dweb + kf, d + wk + kf)) continue;
    float de = min(sd_ucap(q, A, M, we, we * wp), sd_ucap(q, B, M, we, we * wp));
    dweb = smin(dweb, de, kf);
}
d = smin(d, dweb, wk);

// --- 縁のゆらぎ ---
float amp  = detail(1, "edge_amp");
float freq = detail(1, "edge_freq");
int   seed = detail(1, "seed");
d += (noise(q * freq + set(seed * 1.37, seed * 0.71, 0)) - 0.5) * 2 * amp;

// --- 2D形状を 厚さ1ボクセルの板にする (Convert Volume で上面を取るため) ---
float hz = chf("../CTRL/domain") / max(chi("../CTRL/divs"), 1) * 0.5;
@density = -max(d, abs(@P.z) - hz);
// AA マスク用に、板にする前の 2D 距離 (外側が正) をそのまま残す
@sd = d;
'''


# ---------------------------------------------------------------------------
# explore: プリセット間の補間を VEX に埋め込む
# ---------------------------------------------------------------------------

PRESET_ORDER = ("first", "goo", "stylish")
PRESET_LABELS = ("First（最初の版）", "Current（ぬめっと）", "Stylish（細く流れる）")
_INT_PARMS = {"tendrils", "segs", "body_lumps", "breakup_count", "drops", "streaks", "rhythm_period"}


def _gen_vex_with_explore():
    """GEN_VEX の chf/chi("../CTRL/x") のうち、プリセットに含まれる x を
    P_x (Enable Blend 時は From/To プリセットの補間値、それ以外は CTRL の値) に置き換える。"""
    import re
    names = sorted(set().union(*[PRESETS[k].keys() for k in PRESET_ORDER]))
    lines = ["// ---- Explore: パラメータの実値 (生成コード) ----"]
    for n in names:
        v = [float(PRESETS[k].get(n, PRESETS["stylish"].get(n, 0.0))) for k in PRESET_ORDER]
        sel = "((%%s == 0) ? %r : ((%%s == 1) ? %r : %r))" % (v[0], v[1], v[2])
        lines.append('float P_%s = chf("../CTRL/%s");' % (n, n))
        lines.append("if (ex_on) { float a_ = %s; float b_ = %s; P_%s = a_ + (b_ - a_) * ex_t; }"
                     % (sel % ("ex_a", "ex_a"), sel % ("ex_b", "ex_b"), n))
    code = GEN_VEX.replace("//@@EXPLORE_PARMS@@", "\n".join(lines))
    head, body = code.split("// ---- Explore: パラメータの実値 (生成コード) ----", 1)
    for n in names:
        body = re.sub(r'chi\("\.\./CTRL/%s"\)' % n, "int(rint(P_%s))" % n, body)
        body = re.sub(r'chf\("\.\./CTRL/%s"\)' % n, "P_%s" % n, body)
    # P_x の宣言行そのものは chf のまま残す
    body = re.sub(r'float P_(\w+) = P_\1;', r'float P_\1 = chf("../CTRL/\1");', body)
    return head + "// ---- Explore: パラメータの実値 (生成コード) ----" + body


AA_VEX = r'''
// 入力 1 = ink_sdf (sd: 2D 距離, 外側が正)
// alpha = 縁で 0.5、内側へ AA 幅 / 2 で 1、外側へ AA 幅 / 2 で 0 (距離そのものから計算する解析的 AA)
float px = chf("../CTRL/domain") / max(chi("../CTRL/aa_res"), 1);
float w  = max(chf("../CTRL/aa_width"), 0.0001) * px;
float dd = volumesample(1, "sd", set(@P.x, @P.y, 0));
@alpha = clamp(0.5 - dd / w, 0.0, 1.0);
'''


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _warn(msg):
    print("[ink_splat_sdf] WARNING: " + msg)


def _parm(node, names):
    if isinstance(names, str):
        names = [names]
    for n in names:
        p = node.parm(n)
        if p is not None:
            return p
        pt = node.parmTuple(n)
        if pt is not None:
            return pt[0]
    for n in names:  # 内部名が違うバージョン向け: 表示ラベルで探す
        for p in node.parms():
            try:
                if p.parmTemplate().label().strip().lower() == n.lower():
                    return p
            except Exception:
                pass
    _warn("%s: parm %s not found (parms=%s)"
          % (node.path(), names, [q.name() for q in node.parms()][:40]))
    return None


def _set(node, names, value):
    p = _parm(node, names)
    if p is not None:
        p.set(value)


def _expr(node, names, expr):
    p = _parm(node, names)
    if p is not None:
        p.setExpression(expr, HS)


def _tuple(node, name, values, expr=False):
    pt = node.parmTuple(name)
    if pt is None:
        _warn("%s: parm tuple '%s' not found" % (node.path(), name))
        return
    for p, v in zip(pt, values):
        if expr and isinstance(v, str):
            p.setExpression(v, HS)
        else:
            p.set(v)


def _menu(node, name, keys):
    p = node.parm(name)
    if p is None:
        _warn("%s: menu '%s' not found" % (node.path(), name))
        return
    items, labels = p.menuItems(), p.menuLabels()
    for i, (it, lb) in enumerate(zip(items, labels)):
        for k in keys:
            if k.lower() in it.lower() or k.lower() in lb.lower():
                if p.parmTemplate().type() == hou.parmTemplateType.String:
                    p.set(it)
                else:
                    p.set(i)
                return
    _warn("%s: menu '%s' has no item %s (labels=%s)"
          % (node.path(), name, keys, list(labels)))


def _node(geo, typ, name, inputs=()):
    n = geo.createNode(typ, name)
    for i, src in enumerate(inputs):
        if src is not None:
            n.setInput(i, src)
    return n


def C(name):
    return 'ch("../CTRL/%s")' % name


# ---------------------------------------------------------------------------
# CTRL parameters
# ---------------------------------------------------------------------------

def _add_ctrl_parms(ctrl):
    I, F, T = hou.IntParmTemplate, hou.FloatParmTemplate, hou.ToggleParmTemplate

    def f(name, label, default, lo, hi):
        return F(name, label, 1, default_value=(default,), min=lo, max=hi)

    def i(name, label, default, lo, hi):
        return I(name, label, 1, default_value=(default,), min=lo, max=hi)

    folders = [
        ("explore", "揺らぎ（First ↔ Current）", [
            T("explore_on", "揺らぎを有効にする", default_value=True),
            hou.MenuParmTemplate("explore_from", "始点", PRESET_ORDER, menu_labels=PRESET_LABELS, default_value=0),
            hou.MenuParmTemplate("explore_to", "終点", PRESET_ORDER, menu_labels=PRESET_LABELS, default_value=1),
            f("explore_t", "揺らぎ（0 = 始点 / 1 = 終点）", 0.5, 0.0, 1.0),
            T("explore_sweep", "シートで揺らぎを並べる（列 = 揺らぎ / 行 = シード）", default_value=False),
        ]),
        ("body", "本体", [
            i("seed", "シード", 0, 0, 1000),
            f("body_radius", "本体の半径", 0.6, 0.1, 1.5),
            f("body_elong", "本体の伸び（1未満 = 横に広い）", 0.85, 0.3, 3.0),
            i("body_lumps", "縁のこぶの数", 5, 0, 20),
            f("body_lump_size", "こぶの大きさ", 0.3, 0.0, 0.8),
            f("body_irreg", "こぶの不揃いさ", 0.3, 0.0, 1.0),
        ]),
        ("direction", "方向", [
            f("directionality", "方向性（0 = 放射状）", 0.6, 0.0, 1.0),
            f("dir_angle", "軸の角度", 110.0, -180.0, 180.0),
            f("dir_rand", "軸のランダム（±度）", 25.0, 0.0, 180.0),
            f("forward_bias", "前方への偏り", 1.0, 0.0, 1.0),
            f("fan_angle", "扇の開き角（度）", 170.0, 5.0, 360.0),
        ]),
        ("tendrils", "飛沫線", [
            i("tendrils", "本数", 15, 0, 40),
            f("ten_len_min", "長さ 最小", 0.85, 0.1, 3.0),
            f("ten_len_max", "長さ 最大", 1.75, 0.1, 3.5),
            f("ten_len_bias", "長さの偏り（1より大 = 短めが多い）", 1.6, 0.3, 5.0),
            f("long_chance", "長い線の確率", 0.25, 0.0, 1.0),
            f("long_scale", "長い線の倍率", 1.7, 1.0, 4.0),
            f("stub_chance", "短い突起の確率", 0.15, 0.0, 1.0),
            f("angle_jitter", "角度のばらつき（0 = 等角度）", 0.3, 0.0, 1.5),
            f("length_rhythm", "長さのリズム", 0.0, 0.0, 1.0),
            i("rhythm_period", "リズムの周期", 3, 2, 6),
            f("ten_width_min", "根本の太さ 最小", 0.06, 0.003, 0.3),
            f("ten_width_max", "根本の太さ 最大", 0.13, 0.003, 0.4),
            f("ten_width_bias", "太さの偏り（1より大 = 細めが多い）", 1.3, 0.3, 5.0),
            f("root_blend", "根本のなじみ（× なじみ）", 2.2, 1.0, 5.0),
            f("ten_thin", "中ほどの細さ", 0.1, 0.05, 1.0),
            f("root_power", "根本の細り方（べき）", 1.0, 0.5, 10.0),
            f("bulb_power", "玉への膨らみ方（べき）", 7.0, 1.0, 20.0),
            f("bulb_min", "玉の大きさ 最小（× 根本）", 0.9, 0.0, 4.0),
            f("bulb_max", "玉の大きさ 最大（× 根本）", 1.7, 0.0, 5.0),
            f("bulb_bias", "玉の偏り（1より大 = 小さめが多い）", 1.5, 0.3, 5.0),
            f("bulb_chance", "玉が付く確率", 0.4, 0.0, 1.0),
            f("wobble", "うねり", 0.0, 0.0, 0.3),
            f("waves", "うねりの波数", 1.0, 0.2, 4.0),
            f("bend", "曲がり", 0.28, 0.0, 0.6),
            f("bend_coherence", "曲がりの向きのそろい", 0.85, 0.0, 1.0),
            i("segs", "分割数", 16, 3, 48),
            f("detach", "ちぎれ滴の確率", 0.35, 0.0, 1.0),
            i("breakup_count", "ちぎれ滴の数（最大）", 2, 1, 6),
            f("breakup_size", "ちぎれ滴の大きさ", 0.6, 0.1, 1.5),
            f("breakup_elong", "ちぎれ滴の細長さ", 3.0, 0.0, 6.0),
            f("breakup_gap", "ちぎれ滴の間隔", 0.1, 0.0, 0.5),
            f("breakup_point", "ちぎれ滴の尖り", 1.0, 0.0, 1.0),
        ]),
        ("streaks", "長い細線", [
            i("streaks", "本数", 0, 0, 12),
            f("streak_len", "長さ", 2.6, 0.5, 4.0),
            f("streak_width", "太さ", 0.016, 0.003, 0.08),
            f("streak_breaks", "途切れ", 0.25, 0.0, 0.9),
        ]),
        ("drops", "飛沫", [
            i("drops", "数", 24, 0, 200),
            f("drop_spread", "広がり", 1.9, 0.5, 3.0),
            f("drop_rmin", "大きさ 最小", 0.012, 0.003, 0.2),
            f("drop_rmax", "大きさ 最大", 0.09, 0.01, 0.4),
            f("drop_bias", "小粒の多さ", 2.5, 0.5, 6.0),
            f("drop_tail", "尾の長さ", 1.6, 0.0, 3.0),
            f("drop_tail_chance", "尾が付く確率", 0.9, 0.0, 1.0),
            f("splash_scale", "飛沫の倍率（飛沫 + 玉）", 1.0, 0.2, 3.0),
        ]),
        ("look", "見た目", [
            f("smooth", "なじみ（スムーズ結合）", 0.07, 0.0, 0.3),
            f("edge_amp", "縁のノイズ 強さ", 0.0, 0.0, 0.05),
            f("edge_freq", "縁のノイズ 細かさ", 4.0, 0.5, 20.0),
        ]),
        ("web", "膜（ボロノイ）", [
            T("web_enable", "膜を有効にする", default_value=True),
            f("web_amount", "膜の量", 0.8, 0.0, 1.0),
            f("web_out", "膜の深さ（本体の縁 → 先端）", 0.85, 0.1, 1.0),
            f("web_sag", "外縁のたわみ（張力）", 0.22, 0.0, 0.6),
            f("web_max_edge", "膜の最大スパン", 2.0, 0.1, 4.0),
            f("web_cell", "穴の大きさ", 0.16, 0.03, 1.0),
            f("web_size_var", "穴の大きさのばらつき", 0.6, 0.0, 1.0),
            f("web_width", "筋の太さ", 0.014, 0.003, 0.1),
            f("web_width_rand", "筋の太さのばらつき", 0.5, 0.0, 1.0),
            f("web_width_bias", "太さの偏り（1より大 = 細い筋が多い）", 1.8, 0.2, 6.0),
            f("web_pinch", "筋のくびれ（張力）", 0.5, 0.1, 1.0),
            f("web_fillet", "膜同士のつなぎのR", 0.025, 0.0, 0.2),
            f("web_join", "膜と本体・飛沫線のつなぎのR", 0.025, 0.0, 0.3),
            f("web_small_ref", "小さい飛沫の基準サイズ", 0.08, 0.005, 0.4),
            f("web_small_falloff", "小さい飛沫の減衰", 3.0, 0.0, 6.0),
        ]),
        ("aa", "アンチエイリアス", [
            T("outline_smooth", "輪郭をなめらかにする（ポリゴン）", default_value=True),
            f("outline_step", "輪郭の点の間隔", 0.01, 0.002, 0.1),
            T("aa_on", "AA マスク（2D ボリューム alpha）を出力", default_value=False),
            i("aa_res", "マスクの解像度（ピクセル）", 1024, 64, 8192),
            f("aa_width", "AA の幅（ピクセル）", 1.0, 0.25, 8.0),
        ]),
        ("sheet", "出力・コンタクトシート", [
            i("tiles", "枚数（1 = 単体）", 16, 1, 100),
            i("cols", "列数", 4, 1, 10),
            f("spacing", "間隔", 7.6, 1.0, 12.0),
            f("domain", "描画範囲", 7.2, 2.0, 12.0),
            i("divs", "解像度", 320, 64, 1600),
        ]),
    ]
    ptg = ctrl.parmTemplateGroup()
    for name, label, items in folders:
        # フォルダ名はパラメータ名と重複しないよう接頭辞を付ける
        fld = hou.FolderParmTemplate("fld_" + name, label, folder_type=hou.folderType.Simple)
        for t in items:
            fld.addParmTemplate(t)
        ptg.append(fld)
    ctrl.setParmTemplateGroup(ptg)


# ---------------------------------------------------------------------------
# web (Voronoi) : standard nodes
# ---------------------------------------------------------------------------

SEED = '(ch("../CTRL/seed")+detail("../foreach_meta","iteration",0))'


def _build_web(geo, gen):
    # gen が作った 膜の領域ポリゴン (type -2 の点) だけを残す
    reg = _node(geo, "blast", "web_regions", [gen])
    _set(reg, "group", "@type!=-2")
    _menu(reg, "grouptype", ["point"])

    # 領域に点を散らす (prim density で穴の大きさにばらつき)
    sites = _node(geo, "scatter", "web_sites", [reg])
    _set(sites, ["forcetotal", "useforcetotal"], 0)
    _set(sites, "usedensityattrib", 1)
    _set(sites, "densityattrib", "density")
    _expr(sites, ["densityscale", "density"], '1/pow(%s,2)' % C("web_cell"))
    _expr(sites, ["seed", "globalseed"], "%s+606" % SEED)

    cells = _node(geo, "voronoifracture", "web_cells", [reg, sites])
    fuse = _node(geo, "fuse::2.0", "web_fuse", [cells])
    _set(fuse, ["tol3d", "dist"], 0.0005)
    edges = _node(geo, "convertline", "web_edges", [fuse])

    off = _node(geo, "add", "web_empty")
    sw = _node(geo, "switch", "web_switch", [off, edges])
    _expr(sw, "input", C("web_enable"))
    return sw


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def build(name="ink_splat_sdf", parent_path="/obj", replace=True):
    parent = hou.node(parent_path)
    old = parent.node(name)
    if old is not None:
        if not replace:
            raise hou.Error("%s/%s already exists" % (parent_path, name))
        old.destroy()
    geo = parent.createNode("geo", name)
    for c in geo.children():
        c.destroy()

    ctrl = _node(geo, "null", "CTRL")
    _add_ctrl_parms(ctrl)
    ctrl.setColor(hou.Color((0.9, 0.3, 0.6)))

    # ---- For-Each Number ----
    begin = _node(geo, "block_begin", "foreach_begin")
    meta = _node(geo, "block_begin", "foreach_meta")
    end = _node(geo, "block_end", "foreach_end")
    _set(begin, "blockpath", "../foreach_end")
    _menu(begin, "method", ["input"])
    _set(meta, "blockpath", "../foreach_end")
    _menu(meta, "method", ["metadata"])
    _set(end, "blockpath", "../foreach_begin")
    _set(end, "templatepath", "../foreach_begin")
    _menu(end, "itermethod", ["count"])
    _menu(end, "method", ["merge"])
    _expr(end, "iterations", C("tiles"))

    # ---- SDF の部品 ----
    gen = _node(geo, "attribwrangle", "gen", [begin, meta])
    _menu(gen, "class", ["detail"])
    gen.parm("snippet").set(_gen_vex_with_explore())

    web = _build_web(geo, gen)

    # ---- 薄いボリューム (z は 3 ボクセル) ----
    vol = _node(geo, "volume", "volume")
    _set(vol, "name", "density")
    _tuple(vol, "size", (C("domain"), C("domain"), '3*%s/%s' % (C("domain"), C("divs"))), expr=True)
    _tuple(vol, "t", (0, 0, 0))
    _menu(vol, "uniformsamples", ["max"])
    _expr(vol, "samplediv", C("divs"))

    vol_sd = _node(geo, "volume", "volume_sd")
    _set(vol_sd, "name", "sd")
    _tuple(vol_sd, "size", (C("domain"), C("domain"), '3*%s/%s' % (C("domain"), C("divs"))), expr=True)
    _tuple(vol_sd, "t", (0, 0, 0))
    _menu(vol_sd, "uniformsamples", ["max"])
    _expr(vol_sd, "samplediv", C("divs"))
    vols = _node(geo, "merge", "volumes", [vol, vol_sd])

    sdf = _node(geo, "volumewrangle", "ink_sdf", [vols, gen, web])
    sdf.parm("snippet").set(SDF_VEX)

    # ---- ポリゴン化 -> 上面だけ -> 平面 -> 1枚 ----
    mesh = _node(geo, "convertvolume", "to_polygons", [sdf])
    _set(mesh, "group", "@name=density")
    _set(mesh, ["isovalue", "isoval", "iso"], 0.0)

    top = _node(geo, "groupcreate", "top_faces", [mesh])
    _set(top, "groupname", "top")
    _menu(top, "grouptype", ["prim"])
    _set(top, "groupbase", 0)
    _set(top, "groupnormal", 1)
    _tuple(top, "dir", (0, 0, 1))
    _set(top, "angle", 30)

    keep = _node(geo, "blast", "keep_top", [top])
    _set(keep, "group", "top")
    _menu(keep, "grouptype", ["prim"])
    _set(keep, "negate", 1)

    flat = _node(geo, "xform", "flatten", [keep])
    _tuple(flat, "s", (1, 1, 0))

    outline = _node(geo, "divide", "one_polygon", [flat])
    _set(outline, "convex", 0)
    _set(outline, "removesh", 1)

    # ---- ラベルとグリッド配置 ----
    font = _node(geo, "font", "label")
    sweep = '(ch("../CTRL/explore_on")*ch("../CTRL/explore_sweep"))'
    _set(font, "text",
         '`if(%s, ch("../CTRL/seed")+floor(detail("../foreach_meta","iteration",0)/ch("../CTRL/cols")), %s)`'
         '  `if(%s, "t " + ftoa(round(100*(detail("../foreach_meta","iteration",0)%%ch("../CTRL/cols"))/max(ch("../CTRL/cols")-1,1))/100), "")`'
         % (sweep, SEED, sweep))
    _set(font, "fontsize", 0.35)
    _tuple(font, "t", (0.0, '-%s*0.5+0.2' % C("domain"), 0.0), expr=True)
    # 輪郭のギザギザを丸める: サブディビジョン曲線として取り直す
    smooth = _node(geo, "resample", "outline_smooth", [outline])
    _menu(smooth, "treatpolysas", ["subd"])
    _expr(smooth, "length", C("outline_step"))
    smooth_sw = _node(geo, "switch", "outline_smooth_switch", [outline, smooth])
    _expr(smooth_sw, "input", C("outline_smooth"))

    tag = _node(geo, "attribcreate", "tag_tile", [smooth_sw])
    _set(tag, "numattr", 2)
    for idx, (nm, ex) in enumerate([("tile", 'detail("../foreach_meta","iteration",0)'),
                                    ("is_ink", "1")], 1):
        _set(tag, "name%d" % idx, nm)
        _menu(tag, "class%d" % idx, ["prim"])
        _menu(tag, "type%d" % idx, ["float"])
        _set(tag, "size%d" % idx, 1)
        pp = tag.parm("value%dv1" % idx)
        if pp is not None:
            pp.setExpression(ex, HS)
        else:
            _warn("%s: value%dv1 not found" % (tag.path(), idx))
    # 画像用 AA マスク: 2D ボリューム alpha (縁を AA 幅ピクセルでなめらかに)
    aa_vol = _node(geo, "volume", "aa_volume")
    _set(aa_vol, "name", "alpha")
    _tuple(aa_vol, "size", (C("domain"), C("domain"), '%s/%s' % (C("domain"), C("aa_res"))), expr=True)
    _tuple(aa_vol, "t", (0, 0, 0))
    _menu(aa_vol, "uniformsamples", ["max"])
    _expr(aa_vol, "samplediv", C("aa_res"))
    aa = _node(geo, "volumewrangle", "aa_mask", [aa_vol, sdf])
    aa.parm("snippet").set(AA_VEX)
    aa_empty = _node(geo, "add", "aa_empty")
    aa_sw = _node(geo, "switch", "aa_switch", [aa_empty, aa])
    _expr(aa_sw, "input", C("aa_on"))

    merged = _node(geo, "merge", "merge_label", [tag, font, aa_sw])

    it = 'detail("../foreach_meta","iteration",0)'
    layout = _node(geo, "xform", "layout", [merged])
    _tuple(layout, "t", (
        '(%s %% %s)*%s' % (it, C("cols"), C("spacing")),
        '-floor(%s/%s)*%s' % (it, C("cols"), C("spacing")),
        0), expr=True)

    end.setInput(0, layout)
    out = _node(geo, "null", "OUT", [end])
    out.setDisplayFlag(True)
    out.setRenderFlag(True)

    geo.layoutChildren()
    ctrl.setSelected(True, clear_all_selected=True)
    print("[ink_splat_sdf] built: " + geo.path())
    return geo


# ---------------------------------------------------------------------------
# presets
# ---------------------------------------------------------------------------

PRESETS = {'first': {'angle_jitter': 0.35,
           'bend': 0.0,
           'bend_coherence': 0.0,
           'body_elong': 1.0,
           'body_irreg': 0.45,
           'body_lump_size': 0.4,
           'body_lumps': 0,
           'body_radius': 0.6,
           'breakup_count': 1,
           'breakup_elong': 0.0,
           'breakup_gap': 0.08,
           'breakup_point': 0.0,
           'breakup_size': 0.75,
           'bulb_bias': 1.0,
           'bulb_chance': 0.6,
           'bulb_max': 1.6,
           'bulb_min': 1.2,
           'bulb_power': 6.0,
           'detach': 0.4,
           'dir_angle': 110.0,
           'dir_rand': 10.0,
           'directionality': 0.0,
           'drop_bias': 1.5,
           'drop_rmax': 0.12,
           'drop_rmin': 0.03,
           'drop_spread': 1.7,
           'drop_tail': 1.2,
           'drop_tail_chance': 0.0,
           'drops': 14,
           'edge_amp': 0.0,
           'fan_angle': 200.0,
           'forward_bias': 1.0,
           'long_chance': 0,
           'long_scale': 1.6,
           'root_blend': 1.0,
           'root_power': 1.0,
           'segs': 16,
           'smooth': 0.15,
           'streaks': 0,
           'stub_chance': 0,
           'ten_len_bias': 1.0,
           'ten_len_max': 1.6,
           'ten_len_min': 0.9,
           'ten_thin': 0.15,
           'ten_width_bias': 1.0,
           'ten_width_max': 0.14,
           'ten_width_min': 0.07,
           'tendrils': 5,
           'waves': 1.0,
           'wobble': 0.0},
 'goo': {'angle_jitter': 0.35,
         'bend': 0.3,
         'bend_coherence': 0.0,
         'body_elong': 0.45,
         'body_irreg': 0.45,
         'body_lump_size': 0.4,
         'body_lumps': 10,
         'body_radius': 0.72,
         'breakup_count': 3,
         'breakup_elong': 2.2,
         'breakup_gap': 0.08,
         'breakup_point': 0.85,
         'breakup_size': 0.75,
         'bulb_bias': 1.0,
         'bulb_chance': 1.0,
         'bulb_max': 2.0,
         'bulb_min': 1.2,
         'bulb_power': 5.0,
         'detach': 0.45,
         'dir_angle': 110.0,
         'dir_rand': 10.0,
         'directionality': 0.85,
         'drop_bias': 1.5,
         'drop_rmax': 0.12,
         'drop_rmin': 0.03,
         'drop_spread': 1.7,
         'drop_tail': 1.2,
         'drop_tail_chance': 0.8,
         'drops': 14,
         'edge_amp': 0.0,
         'fan_angle': 200.0,
         'forward_bias': 1.0,
         'long_chance': 0.25,
         'long_scale': 1.6,
         'root_blend': 2.0,
         'root_power': 1.0,
         'segs': 16,
         'smooth': 0.13,
         'streaks': 0,
         'stub_chance': 0.3,
         'ten_len_bias': 1.3,
         'ten_len_max': 1.65,
         'ten_len_min': 0.7,
         'ten_thin': 0.5,
         'ten_width_bias': 1.0,
         'ten_width_max': 0.13,
         'ten_width_min': 0.06,
         'tendrils': 11,
         'waves': 1.0,
         'wobble': 0.05},
 'stylish': {'angle_jitter': 0.3,
             'bend': 0.28,
             'bend_coherence': 0.85,
             'body_elong': 0.85,
             'body_irreg': 0.3,
             'body_lump_size': 0.3,
             'body_lumps': 5,
             'body_radius': 0.6,
             'breakup_count': 2,
             'breakup_elong': 3.0,
             'breakup_gap': 0.1,
             'breakup_point': 1.0,
             'breakup_size': 0.6,
             'bulb_bias': 1.5,
             'bulb_chance': 0.4,
             'bulb_max': 1.7,
             'bulb_min': 0.9,
             'bulb_power': 7.0,
             'detach': 0.35,
             'dir_angle': 110.0,
             'dir_rand': 25.0,
             'directionality': 0.6,
             'drop_bias': 2.5,
             'drop_rmax': 0.09,
             'drop_rmin': 0.012,
             'drop_spread': 1.9,
             'drop_tail': 1.6,
             'drop_tail_chance': 0.9,
             'drops': 24,
             'edge_amp': 0.0,
             'fan_angle': 170.0,
             'forward_bias': 1.0,
             'long_chance': 0.25,
             'long_scale': 1.7,
             'root_blend': 2.2,
             'root_power': 1.0,
             'segs': 16,
             'smooth': 0.07,
             'streaks': 0,
             'stub_chance': 0.15,
             'ten_len_bias': 1.6,
             'ten_len_max': 1.75,
             'ten_len_min': 0.85,
             'ten_thin': 0.1,
             'ten_width_bias': 1.3,
             'ten_width_max': 0.13,
             'ten_width_min': 0.06,
             'tendrils': 15,
             'waves': 1.0,
             'wobble': 0.0}}


def apply_preset(name="stylish", node="/obj/ink_splat_sdf/CTRL"):
    """CTRL のパラメータをプリセットの値にする (seed と出力設定はそのまま)。
        isd.apply_preset("stylish")  # 細く尖ったハネが流れる形 (初期値)
        isd.apply_preset("goo")      # 太くぬめっとした形 (黄色い参考画像寄り)
        isd.apply_preset("first")    # 一番最初の版に近い形
    """
    ctrl = hou.node(node)
    if ctrl is None:
        raise hou.Error("CTRL not found: " + node)
    for k, v in PRESETS[name].items():
        p = ctrl.parm(k)
        if p is None:
            _warn("preset %s: parm %s not found" % (name, k))
            continue
        p.set(v)
    print("[ink_splat_sdf] preset applied: " + name)
