# -*- coding: utf-8 -*-
"""
sdkit.py — Substance Designer グラフを Python で組み立てるための共通ヘルパー

- setp()    : パラメータ設定（ID は完全一致→大小無視→部分一致で解決、型は自動判定）
- connect() : ピン接続（ID 省略時は最初の入出力）
- lib()     : ライブラリノードを identifier で検索して配置
- atom()    : アトミックノード（sbs::compositing::*）を配置
- bitmap()  : 画像ファイルを Bitmap ノードとして配置
- blend() / blur() / output()

合わない ID は例外で止めずに [WARN] と候補一覧をコンソールに出す。
"""

import os
import glob
import random

import sd
from sd.api.sdproperty import SDPropertyCategory
from sd.api.sdbasetypes import float2, float4, int2, ColorRGBA
from sd.api.sdvaluefloat import SDValueFloat
from sd.api.sdvaluefloat2 import SDValueFloat2
from sd.api.sdvaluefloat4 import SDValueFloat4
from sd.api.sdvalueint import SDValueInt
from sd.api.sdvalueint2 import SDValueInt2
from sd.api.sdvaluebool import SDValueBool
from sd.api.sdvaluecolorrgba import SDValueColorRGBA
from sd.api.sdvaluestring import SDValueString
from sd.api.sbs.sdsbscompgraph import SDSBSCompGraph
from sd.api.sdapplication import SDApplicationPath

# Shape ノードの Pattern 番号（一般的な並び。違ったら変更）
SHAPE_SQUARE = 0
SHAPE_THORN = 5

# Blend モード番号
BM_ADD, BM_SUB, BM_MUL, BM_ADDSUB, BM_MAX, BM_MIN = 1, 2, 3, 4, 5, 6


# ------------------------------------------------------------------
# 共通
# ------------------------------------------------------------------
ctx = sd.getContext()
app = ctx.getSDApplication()
pkg_mgr = app.getPackageMgr()
PKG_DIR = os.path.join(app.getPath(SDApplicationPath.DefaultResourcesDir), "packages")


def log(msg):
    print("[crumpled] " + msg)


def warn(msg):
    print("[WARN] " + msg)


def _match(props, pid):
    """ID の完全一致 → 大文字小文字無視 → 部分一致 の順で探す"""
    if pid is None:
        return props[0] if props else None
    for p in props:
        if p.getId() == pid:
            return p
    for p in props:
        if p.getId().lower() == pid.lower():
            return p
    for p in props:
        if pid.lower() in p.getId().lower():
            return p
    return None


def _make_value(type_id, v):
    t = type_id.lower()
    if t == "float":
        return SDValueFloat.sNew(float(v))
    if t == "float2":
        return SDValueFloat2.sNew(float2(*v))
    if t == "float4":
        return SDValueFloat4.sNew(float4(*v))
    if t == "int2":
        return SDValueInt2.sNew(int2(*v))
    if t == "bool":
        return SDValueBool.sNew(bool(v))
    if "color" in t:
        return SDValueColorRGBA.sNew(ColorRGBA(*v))
    if t.startswith("int") or "enum" in t:
        return SDValueInt.sNew(int(v))
    # 型が不明なときは Python の値から推測
    if isinstance(v, bool):
        return SDValueBool.sNew(v)
    if isinstance(v, int):
        return SDValueInt.sNew(v)
    if isinstance(v, float):
        return SDValueFloat.sNew(v)
    if len(v) == 2:
        return SDValueFloat2.sNew(float2(*v))
    return SDValueFloat4.sNew(float4(*v))


def setp(node, pid, value):
    props = list(node.getProperties(SDPropertyCategory.Input))
    p = _match(props, pid)
    if p is None:
        warn("param '%s' not found on %s. available: %s"
             % (pid, node.getDefinition().getId(), [x.getId() for x in props]))
        return
    try:
        node.setInputPropertyValueFromId(p.getId(), _make_value(p.getType().getId(), value))
    except Exception as e:
        warn("set '%s' failed on %s: %s" % (p.getId(), node.getDefinition().getId(), e))


def connect(src, dst, in_id=None, out_id=None):
    if src is None or dst is None:
        return
    outs = [p for p in src.getProperties(SDPropertyCategory.Output) if p.isConnectable()]
    ins = [p for p in dst.getProperties(SDPropertyCategory.Input) if p.isConnectable()]
    op = _match(outs, out_id)
    ip = _match(ins, in_id)
    if op is None or ip is None:
        warn("connect failed %s -> %s(%s). inputs: %s"
             % (src.getDefinition().getId(), dst.getDefinition().getId(), in_id,
                [x.getId() for x in ins]))
        return
    src.newPropertyConnectionFromId(op.getId(), dst, ip.getId())


# ------------------------------------------------------------------
# ライブラリノードの検索
# ------------------------------------------------------------------
_res_cache = {}


def lib_resource(identifier, keyword):
    if identifier in _res_cache:
        return _res_cache[identifier]
    # 1) 既に読み込まれているパッケージから
    for pkg in pkg_mgr.getPackages():
        try:
            r = pkg.findResourceFromUrl(identifier)
        except Exception:
            r = None
        if r:
            _res_cache[identifier] = r
            return r
    # 2) ライブラリフォルダの .sbs から
    files = glob.glob(os.path.join(PKG_DIR, "**", "*%s*.sbs" % keyword), recursive=True)
    for f in files:
        try:
            pkg = pkg_mgr.loadUserPackage(f)
            r = pkg.findResourceFromUrl(identifier) if pkg else None
        except Exception:
            r = None
        if r:
            _res_cache[identifier] = r
            return r
    warn("library node '%s' not found (searched %d files)" % (identifier, len(files)))
    _res_cache[identifier] = None
    return None


# ------------------------------------------------------------------
# ノード作成
# ------------------------------------------------------------------
graph = None
package = None


def new_graph(name, size_log2=11):
    """新しいパッケージにグラフを作り、以降の atom()/lib() の作成先にする"""
    global graph, package
    pkg = pkg_mgr.newUserPackage()
    package = pkg
    graph = SDSBSCompGraph.sNew(pkg)
    graph.setIdentifier(name)
    try:
        graph.setInputPropertyValueFromId(
            "$outputsize", SDValueInt2.sNew(int2(size_log2, size_log2)))
    except Exception as e:
        warn("output size: %s" % e)
    return graph


def open_in_editor(g):
    try:
        app.getQtForPythonUIMgr().openResourceInEditor(g)
    except Exception:
        pass


def atom(kind, pos):
    n = graph.newNode("sbs::compositing::" + kind)
    n.setPosition(float2(*pos))
    return n


def lib(identifier, keyword, pos):
    r = lib_resource(identifier, keyword)
    if r is None:
        return None
    n = graph.newInstanceNode(r)
    n.setPosition(float2(*pos))
    return n


def bitmap(path, pos, embed=False):
    """画像ファイルを Bitmap リソースとして読み込み、ノードとして配置する（既定はリンク）"""
    from sd.api.sdresourcebitmap import SDResourceBitmap
    from sd.api.sdresource import EmbedMethod
    if not os.path.exists(path):
        warn("bitmap not found: %s" % path)
        return None
    method = EmbedMethod.CopiedAndLinked if embed else EmbedMethod.Linked
    res = SDResourceBitmap.sNewFromFile(package, path, method)
    n = graph.newInstanceNode(res)
    n.setPosition(float2(*pos))
    return n


def blend(fg, bg, mode, opacity, pos):
    if fg is None:
        return bg
    b = atom("blend", pos)
    connect(fg, b, "source")
    connect(bg, b, "destination")
    setp(b, "blendingmode", mode)
    setp(b, "opacitymult", opacity)
    return b


def blur(src, amount, pos):
    if src is None:
        return None
    b = atom("blur", pos)
    connect(src, b, "input1")
    setp(b, "intensity", amount)
    return b


def output(src, name, pos):
    o = atom("output", pos)
    connect(src, o, "inputNodeOutput")
    try:
        o.setAnnotationPropertyValueFromId("identifier", SDValueString.sNew(name))
        o.setAnnotationPropertyValueFromId("label", SDValueString.sNew(name))
    except Exception as e:
        warn("output naming failed: %s" % e)
    return o


