# one_stroke

一筆の塗り跡7種。**Pixel Processor を使わず、既存ノードだけ**で組む。`Random Seed` を変えると別の一筆になる。

![preview](preview.png)

各行が1つのグラフ、列は Random Seed 1〜4（疑似 SD での計算）。

| グラフ | 内容 | 元の表現 |
|---|---|---|
| `wipe` | 流した水色を拭い取った跡。グレーの膜・始めの縮れ・終わりの毛羽 | wipe_paint / wipe_sheet |
| `ink_solid` / `ink_dry` / `ink_flood` | 濃い墨／擦れた墨／擦れ→べた | ink_strokes の slit / dry / flood |
| `paint_slab` / `paint_dry` / `paint_scrape` | 厚塗り／かすれ／削り | paint_layers の slab / drybrush / scrape |

## 使い方

1. SD の Python Editor で `build_sd.py` を Run → 7グラフ入りのパッケージができる
2. グラフの何もない所をクリックし、`Random Seed` を変えると形・筋・かすれがまとめて変わる
3. 色は Uniform Color ノード、効き具合はスライダーで変える

出力: `color`（RGBA）/ `basecolor` / `opacity` / `height`

まず1つだけ試すなら冒頭の `ONLY = ["ink_dry"]`。

## 使うノード

- ライブラリ: Perlin Noise、Gradient Axial
- 基本ノード: Transformation 2D、Levels、Blend、Directional Warp、Uniform Color、Channel Shuffle

## しくみ

| 作るもの | 方法 |
|---|---|
| 筋 | Perlin Noise を Transformation 2D で縦に引き伸ばす |
| 輪郭 | グラデーションにノイズを Add Sub で足し、Levels で切る |
| 角の丸み | 4辺のなだらかな坂を Multiply し、0.5 で切る |
| かすれ | 「絵の具の量」と「目」を半分ずつ混ぜ、Levels で切る |
| 毛羽 | 終わりへ向かう坂に筋を Add Sub で足し、Levels で切る |
| 陰影 | 高さと、少しずらした高さの差（Blend の Subtract） |
| 反り | 最後にまとめて Directional Warp |

## スライダー

共通: `vary` 形のばらつき / `bend` 反り / `light` 陰影の強さ

| グラフ | スライダー |
|---|---|
| `wipe` | `film` グレーの膜の濃さ / `comb` 終わりの毛羽 / `bead` 始めの縮れ |
| `ink_solid` | `crack` 白い割れ筋 |
| `ink_dry` / `ink_flood` | `load` 墨の量 / `turn` 埋まり始めのばらつき（flood のみ） |
| `paint_*` | `dry` かすれ / `thick` 毛筋の深さ |

## SD の外での画像化

`python simulate.py`（numpy, opencv-python が必要）。`build_sd.py` が置いたノードを疑似 SD で受け取り、そのまま計算する。

## 検証状況

- SD 上では未実行
- ノードの入出力名は、SD 16.0.5 の実機で記録された公開の一覧と照合済み。照合できていないのは Channel Shuffle の `input2` と `channelred`〜`channelalpha`、`$format` の値 `16_bits_per_channel`。RGBA にまとめられない場合も `basecolor` と `opacity` は使える
- 名前が合わないときは止まらず `[WARN]` と候補一覧を出す
- SD の Perlin Noise は疑似 SD と同じ模様にはならない。濃淡の幅も違う可能性があり、かすれが多すぎる・少なすぎるときは冒頭の `NOISE_LOW` / `NOISE_HIGH` で合わせる
- 塗りが上下逆に出たら `GRADIENT_FLIP = True`
