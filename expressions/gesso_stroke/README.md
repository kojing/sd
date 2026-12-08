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

- 断面の形を描き込むと「硬いリボンを型押し」したようになる。そこで **刷毛が絵の具を押し広げる簡易シミュレーション** にした。
  刷毛を経路に沿って少しずつ押し付け、1 回ごとに
  1. 刷毛の底より上の絵の具をすくい取る
  2. 中央の絵の具を縁の内側へ絞り出す（縁の盛り上がり）
  3. 刷毛に含んだ絵の具を低い所へ塗り残す（足りなくなると後半がかすれる）
  4. すくった分は左右（なだらかな土手）と前（曲がり角・持ち上げで塊）へ押し出し、残りは刷毛に戻す
- 刷毛の底は端ほど持ち上がる（断面の丸み）。毛のまとまりの凹凸がそのまま、すくい跡の筋になる
- 古い塗りの上では刷毛が乗り上げる（重なりが厚く盛り上がる）。
  乗り上げるのは経路上で十分前に塗った所だけ（直前の自分に乗り上げると絵の具が一気に減って途中で消える）
- 毛先は中央が先に出て端が遅れる弓なり（重なりの前縁が直線の段にならない）
- 押し付ける力のムラで厚みにムラを出す。最後に絵の具をわずかにだれさせる
- 経路は「前に進みながら回る」トロコイド。縦長の輪を前のめりに傾けると、筆記体の e が続くような折り返しになる
- 下地は尖った尾根のノイズを 3 段重ねて歪ませ、塗りムラで強い所と平らな所を作る。ストロークの下では隠れる

## 調整パラメータ

| どこ | 名前 | 役割 |
|---|---|---|
| gen_height.py | `STROKE_ANGLE` / `STROKE_SPAN` | 進む向き／長さ |
| gen_height.py | `LOOPS` / `LOOP_RX` / `LOOP_RY` / `LOOP_TILT` | 輪の数・幅・高さ・前のめり |
| gen_height.py | `BRUSH_WIDTH` / `WIDTH_VAR` / `EDGE_RAGGED` / `BRUSH_CONTACT` | 刷毛の幅／幅のゆらぎ／縁のガタつき／触れている長さ |
| gen_height.py | `THICKNESS` / `THICKNESS_FADE` / `PRESSURE_VAR` / `BRUSH_CURVE` | 塗り残す厚み／後半の薄まり／厚みのムラ／断面の丸み |
| gen_height.py | `PAINT_LOAD` | 刷毛に含ませる量（減らすと後半がかすれる） |
| gen_height.py | `SQUEEZE` | 縁へ絞り出す量（縁の盛り上がり） |
| gen_height.py | `SCRAPE` / `DEPOSIT` / `PUSH_SIDE` / `PUSH_FRONT` | すくい取り／塗り残し／横と前への押し出し |
| gen_height.py | `RIDE` | 古い塗りに乗り上げる量（重なりの厚み） |
| gen_height.py | `BRISTLE_COUNT` / `BRISTLE_DEPTH` | すくい跡の筋の本数・深さ |
| gen_height.py | `SLUMP` / `SIM_RES` | 絵の具のだれ／シミュレーションの解像度 |
| gen_height.py | `GROUND_AMP` / `GROUND_SCALE` / `GROUND_WARP` | 下地のシワ |
| build_sd.py | `NORMAL_INTENSITY` / `EMBOSS_INTENSITY` / `LIGHT_ANGLE` | 陰影 |
| build_sd.py | `BASE_COLOR` / `HIGHLIGHT` / `SHADOW` | 色 |
| build_sd.py | `AO_HEIGHT_DEPTH` / `AO_RADIUS` / `AO_OPACITY` | 凹みの影 |

## 検証状況

- `gen_height.py`：実行・確認済み（2048px で約 13 秒。ストロークは SIM_RES=640 で計算して拡大）
- `build_sd.py`：SD 上では未実行。Bitmap の読み込み、Ambient Occlusion (HBAO) の identifier
  （`ambient_occlusion_hbao` と仮定）やパラメータ ID が違う場合は `[WARN]` が出る
