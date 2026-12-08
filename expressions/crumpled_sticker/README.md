# crumpled_sticker

くしゃくしゃにしたステッカー／紙のシワ。

![preview](preview.png)

左から basecolor、height、normal（`gen_height.py` が出すプレビュー。SD の Emboss とは陰影の付き方が少し違う）。

## 流れ

1. `python gen_height.py --seed 5`（要 numpy / scipy / pillow）→ `height_5.png`（16bit）
2. SD の Python Editor で `build_sd.py` を Run → height を Bitmap（リンク）で読み込み、normal / basecolor / mask を出すグラフができる

SD には折れ線を描くノードが無いため、シワの形は Python 側で作り、SD 側は陰影・色・形を担当する。
`height_5.png` はリポジトリに同梱しているので、Python 環境が無くても 2 から試せる。

## シワの考え方

- 折れ線は「ほぼ直進＋ときどきカクッと折れる」ランダムウォーク。細かく揺らし続けるとミミズっぽくなる
- 主役の長い折れ（中心から両方向に伸ばし、途中から枝分かれ）＋中くらいの折れ＋細かいクシャ＋幅広のなだらかな折れ
- 主役の折れには少しずらした逆向きの細い線を添え、折り目の段差を出す（強すぎるとケーブル状になる）
- 細かいクシャの6割は大きな折れの近くに寄せ、半分は向きも揃える（実物は折れの周りに沿ってシワが集まる）
- 断面は複数半径のぼかしの合成で「中心が鋭く外へなめらかに消える」形。単一のぼかしだとゴムっぽく、細い三角だと切り傷っぽい
- 低周波ノイズの大きな膨らみと、縦横の布目を少し足す

## 調整パラメータ

| どこ | 名前 | 役割 |
|---|---|---|
| gen_height.py | `MAIN_*` / `MID_*` / `SMALL_*` / `SOFT_*` | 各段の本数・長さ・幅・強さ |
| gen_height.py | `TWIN_OFFSET` / `TWIN_AMP` | 折り目の段差 |
| gen_height.py | `JITTER` / `KINK_PROB` | 線の揺れ／カクッと折れる頻度 |
| gen_height.py | `SMALL_CLUSTER` / `SMALL_ALIGN` | 細かいクシャを寄せる割合／向きを揃える度合い |
| gen_height.py | `BULGE` / `GRAIN` | 大きな膨らみ／布目 |
| build_sd.py | `NORMAL_INTENSITY` / `EMBOSS_INTENSITY` / `LIGHT_ANGLE` | 陰影 |
| build_sd.py | `BASE_COLOR` / `HIGHLIGHT` / `SHADOW` | 色 |
| build_sd.py | `STICKER_SIZE` / `CORNER_SOFTNESS` | ステッカーの形 |

## 検証状況

- `gen_height.py`：実行・確認済み
- `build_sd.py`：SD 上では未実行。Bitmap の読み込み（`SDResourceBitmap.sNewFromFile`）や Emboss のパラメータ ID が違う場合は `[WARN]` が出る
