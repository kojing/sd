# crumpled_sticker

くしゃくしゃにしたステッカー／紙のシワ。

![preview](preview.png)

左から basecolor（Emboss で陰影を焼き込み、角丸マスク適用）、height、normal。
画像は `preview_numpy.py` による近似で、SD の実際の出力とは細部が異なる。

## 考え方

- 折れ目は「中心が鋭く、外側へなめらかに消える」断面にする（Shape の Thorn）。
  細い Pyramid だと切り傷のように見える。
- 長い折れ・枝分かれ・細かいシワの3段に分け、本数は少なく長くする。多いとアルミホイルっぽくなる。
- 高周波 Warp で線をギザギザにしてから、低周波 Warp で大きく曲げる。
- 紙の繊維ノイズはごく弱く（入れすぎるとサンドペーパーになる）。

## ノード構成

1. 0.5 グレーの Uniform に、Shape(Thorn) → Transformation（オフセット）を Add（尾根）/ Subtract（谷）で重ねる
2. Warp（Perlin scale 18）→ Warp（Perlin scale 2.5）→ Blur
3. Perlin → Blur を Add Sub（柔らかい膨らみ）
4. Gaussian Noise を Add Sub（紙の繊維）
5. 出力：height / normal / basecolor（Emboss）/ mask（Square → Blur → Histogram Scan）

## 主な調整パラメータ（build_sd.py 冒頭）

| 名前 | 役割 |
|---|---|
| `SEED` | 折れの配置 |
| `CREASE_TIERS` | 3段それぞれの本数・長さ・幅・強さ |
| `VALLEY_RATIO` | 谷になる割合 |
| `JITTER_*` / `WARP_*` | ギザギザ／大きな曲がり |
| `LOWFREQ_OPACITY` / `FIBER_OPACITY` | 膨らみ／繊維 |

## 検証状況

- SD 上では未実行。Shape の Pattern 番号（Thorn = 5 と仮定）やパラメータ ID が違う場合は `[WARN]` が出る。
