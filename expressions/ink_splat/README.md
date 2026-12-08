# ink_splat

Splatoon 風の 2D インク（飛沫・飛沫線・ちぎれ滴・ボロノイの膜）を、Houdini で SDF から生成する。
この表現だけ Substance Designer ではなく **Houdini**（`build_houdini.py`）。

![preview](preview.png)

行は「揺らぎ」0.2 / 0.5 / 0.8（First → Current の補間）、列はシード違い。膜（ボロノイ）あり、AA マスクで描画。
画像は `preview_numpy.py` による近似で、Houdini とは乱数の出方が違うため同じシードでも形は一致しない。

## 使い方

Houdini の Python Shell で:

```python
import sys, importlib; sys.path.append(r"<sd を clone した場所>/expressions/ink_splat")
import build_houdini as isd; importlib.reload(isd); isd.build()
```

`/obj/ink_splat_sdf` ができる（同名があれば作り直し）。パラメータはすべて `CTRL` ノード（日本語表記）。

```python
isd.apply_preset("stylish")  # 細く流れる形
isd.apply_preset("goo")      # 太くぬめっとした形（Current）
isd.apply_preset("first")    # 一番最初の版に近い形
```

プリセットは「揺らぎを有効にする」がオフのときに形へ反映される（オンの間は 始点／終点 の補間値が優先）。

## 考え方

- 形はすべて **2D SDF の部品**（楕円と、太さの変わるカプセル）を smooth-min でつないだもの。
  プレビューと Houdini で同じ式を使う。
- **飛沫線**は中心から出し、区切り同士は min で 1 本にまとめてから本体と大きめの R でつなぐ
  （根本はぬるっと、途中はでこぼこしない）。
- 太さは「根本と玉が太く、中ほどが細い」べき乗カーブ。玉の大きさ・線の太さは 最小／最大／偏り で振る。
- 角度は扇／残りの円周をそれぞれ **等分してから** ばらつかせる（規則性 → ランダム）。
- **ちぎれ滴**は線の延長上に 1〜N 個、根元側が尖った涙型で並べ、飛んだ向きを出す。
- **膜**は隣り合う飛沫線の間にだけ張る水かき。外縁は中心側へたわむ弧（張力）、中を Voronoi で穴あきに。
- **AA マスク**は SDF の距離から `alpha = clamp(0.5 - 距離 / ピクセル幅, 0, 1)` で解析的に作る。

## ノード構成（/obj/ink_splat_sdf の中）

| ノード | 中身 |
|---|---|
| `CTRL` | 全パラメータ（揺らぎ／本体／方向／飛沫線／長い細線／飛沫／見た目／膜／アンチエイリアス／出力） |
| `gen` | Attribute Wrangle（Detail）。SDF の部品を点として並べ、膜の領域ポリゴンも作る |
| `web_*` | 標準ノード：膜の領域 → Scatter → Voronoi Fracture → Fuse → Convert Line |
| `volume` / `volume_sd` → `ink_sdf` | Volume Wrangle。部品と膜の筋を smooth-min でつないだ 2D SDF（`density`：板にした値 / `sd`：2D 距離） |
| `to_polygons` … `one_polygon` | Convert Volume → 上面だけ → 平面化 → 1 枚のポリゴン |
| `outline_smooth` | 輪郭をサブディビジョン曲線として取り直す（ギザギザ抑制） |
| `aa_mask` | 2D ボリューム `alpha`（画像用 AA マスク） |
| `tag_tile` | 輪郭に `tile`（何枚目か）と `is_ink`（ラベルと区別）を付ける |
| For-Each | コンタクトシート（シード違い／揺らぎのスイープ） |

## 主な調整パラメータ（CTRL）

| フォルダ | 主なもの |
|---|---|
| 揺らぎ | 揺らぎ（0 = 始点 / 1 = 終点）、始点／終点、シートで揺らぎを並べる |
| 方向 | 方向性（0 = 放射状）、軸の角度、扇の開き角、前方への偏り |
| 飛沫線 | 本数、長さ（偏り・長い線・短い突起）、角度のばらつき、根本の太さ、中ほどの細さ、玉への膨らみ方、玉の大きさ、曲がり／そろい、ちぎれ滴（数・細長さ・尖り） |
| 飛沫 | 数、広がり、大きさ、尾 |
| 膜（ボロノイ） | 有効、量、深さ、外縁のたわみ、穴の大きさ／ばらつき、筋の太さ／ばらつき／偏り、くびれ、膜同士のつなぎの R、膜と本体のつなぎの R |
| アンチエイリアス | 輪郭をなめらかに、AA マスクを出力、マスクの解像度、AA の幅 |

## 検証状況

- Houdini 上では未実行（Python 部分は hou のモックで `build()` が最後まで通ることを確認）。
- VEX のコンパイルエラーやパラメータ名の違いがあると、ノードが赤くなる／`[ink_splat_sdf] WARNING` が出る。
- 崩れやすい所：`web_cells`（Voronoi Fracture が平らな膜ポリゴンを分割できるか）、`outline_smooth`（Treat Polygons As の切り替え）。
