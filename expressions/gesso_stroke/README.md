# gesso_stroke

ジェッソを刷毛で厚く塗った跡。斜めに進みながら輪を描いて折り返すストロークと、薄く塗った下地のちりめん状のシワ。

![preview](preview.png)

左から basecolor、height、normal（`gen_height.py` が出すプレビュー。SD の Emboss / HBAO とは陰影の付き方が少し違う）。

## 流れ

1. `python gen_height.py --seed 3`（要 numpy / scipy / pillow）→ `height_3.png`（16bit）と `mask_3.png`（ストロークの範囲）
2. SD の Python Editor で `build_sd.py` を Run → height と mask を Bitmap（リンク）で読み込み、
   height / normal / ambientocclusion / basecolor / mask を出すグラフができる

SD には刷毛のストロークを経路に沿って積むノードが無いため、形は Python 側で作り、SD 側は陰影・色を担当する。
`height_3.png` と `mask_3.png` はリポジトリに同梱しているので、Python 環境が無くても 2 から試せる。

## 塗り跡の考え方

- 経路は「前に進みながら回る」トロコイド。縦長の輪を前のめりに傾けると、筆記体の e が続くような折り返しになる
- 刷毛を経路に沿って少しずつ押し付ける（スタンプ）。断面は
  - 中央の平らな台地（絵の具の厚み）。肩は丸く落とす（切り立たせると型抜きっぽい）
  - 両端に押し出された土手。カーブの外側ほど高くする
  - 進行方向に沿った刷毛の筋。毛の位置は 1 本のストロークで固定し、途中で少しずつ入れ替える。
    筋は弱めに（強いと年輪になる）、塗り進むほど絵の具が減って少しだけ強くなる
  - 左右の縁を別々にガタつかせる
- 自分の古い塗りに重なった所は、下の絵の具を一部残して上に積む（重なりが厚く盛り上がる）。
  経路上で離れているほど「古い」とみなし、連続的に混ぜる（閾値で切ると重なりに直線の段差が出る）。
  縁に近いほど下の絵の具をそのまま残す（重なりの縁に溝や崖ができない）
- 急カーブの内側で、回転中心を越えて裏返るサンプルは捨てる（折り返しに扇状の乱れが出ない）
- 下地は尖った尾根のノイズを 3 段重ねて歪ませ、塗りムラで強い所と平らな所を作る

## 調整パラメータ

| どこ | 名前 | 役割 |
|---|---|---|
| gen_height.py | `STROKE_ANGLE` / `STROKE_SPAN` | 進む向き／長さ |
| gen_height.py | `LOOPS` / `LOOP_RX` / `LOOP_RY` / `LOOP_TILT` | 輪の数・幅・高さ・前のめり |
| gen_height.py | `BRUSH_WIDTH` / `WIDTH_VAR` / `EDGE_RAGGED` | 刷毛の幅／幅のゆらぎ／縁のガタつき |
| gen_height.py | `THICKNESS` / `THICKNESS_FADE` | 絵の具の厚み／塗り進むほど薄くなる割合 |
| gen_height.py | `EDGE_RIDGE` / `EDGE_RIDGE_OUTER` | 両端の土手／カーブの外側を高くする量 |
| gen_height.py | `BRISTLE_COUNT` / `BRISTLE_DEPTH` / `BRISTLE_DRY` | 刷毛の筋の本数・深さ・かすれ |
| gen_height.py | `OVERLAP_KEEP` | 重なりで下の絵の具を残す割合 |
| gen_height.py | `GROUND_AMP` / `GROUND_SCALE` / `GROUND_WARP` | 下地のシワ |
| build_sd.py | `NORMAL_INTENSITY` / `EMBOSS_INTENSITY` / `LIGHT_ANGLE` | 陰影 |
| build_sd.py | `BASE_COLOR` / `HIGHLIGHT` / `SHADOW` | 色 |
| build_sd.py | `AO_HEIGHT_DEPTH` / `AO_RADIUS` / `AO_OPACITY` | 凹みの影 |

## 検証状況

- `gen_height.py`：実行・確認済み（2048px で約 15 秒）
- `build_sd.py`：SD 上では未実行。Bitmap の読み込み、Ambient Occlusion (HBAO) の identifier
  （`ambient_occlusion_hbao` と仮定）やパラメータ ID が違う場合は `[WARN]` が出る
