# ink_strokes

墨・インクの刷毛跡の「重ねる前の素材」7種。Uniform Color と Pixel Processor だけで組む（ライブラリノード・画像・sdkit.py は不要）。

![textures](preview.png)

上段: slit 濃い刷毛 / hatch 密な筋 / dry 擦れ筋 / flood 擦れ→べた
下段: pool 墨だまり / speck 飛沫 / paper 紙

![composite](preview_composite.png)

7種だけを通常のアルファ合成で重ねた例（`compose_demo.py`）。

## 使い方

1. SD の Python Editor で `build_sd.py` を Run → 7グラフ入りのパッケージができる
2. スライダーと「色A」「色B」ノードを変え、`color`（RGBA 8bit、ストレートアルファ）を書き出して重ねる
3. 色を付け直すときは `mask`（16bit）を使う。紙だけは `height`

筆は上から下へ進む。斜めの筆跡は、書き出した画像を回して置く。
まず1つだけ試すなら冒頭の `ONLY = ["slit"]`。重いときは `SIZE_LOG2 = 10`。

## 考え方

見え方は「墨の量」と「紙目」の比較で決まる。墨の量が紙目の高さを超えた画素だけ黒くなる。

- 墨が多い → 紙目まで埋まってべた
- 少ない → 紙目の頭だけに乗って点々になる
- 筋ごとに量を変える → 白い割れ筋、かすれ、墨だまり

```
1 乱数 ─┬→ 2 筋と紙目 ─→ 3 筆跡 ─┬→ 4 色 → color
        └───────────────→        └→ 5 マスク書き出し → mask
              色A・色B（Uniform）→ 4
```

素材の違いは「3 筆跡」の式だけ（`shape_*` 関数）。

## スライダー

| ID | 意味 |
|---|---|
| `seed` | 形。整数で変える |
| `grain` | 筋と紙目の大きさ。拡大して使う素材は小さくすると、並べたとき紙目がそろう |
| `width` / `height` | 筆の幅／筆跡の長さ |
| `slit` / `wet` | 白い割れ筋の多さ／終わりの墨だまり |
| `load` / `fade` | 墨の量／終わりのかすれ |
| `rail` | 両脇に寄った墨の線 |
| `turn` / `spread` | 黒く埋まり始める位置／筋ごとのばらつき |
| `slant` / `amount` | 墨だまりの先端の並びの傾き／数（飛沫では粒の多さ） |
| `drop` | 飛沫の大きさ |
| `thick` / `light` | 紙の凹凸／陰影 |

## SD の外での画像化

`python simulate.py`（numpy, opencv-python, gcc が必要）。
`build_sd.py` が組んだノードを疑似 SD で受け取り、そのまま計算する。素材の PNG は `out/`、一覧は `textures.png`、重ねた例は `composite.png` に出る。
大きいのでリポジトリには入れず、縮小版だけを `preview*.png` として置く。

## 検証状況

- SD 上では未実行。疑似 SD では全グラフが最後まで動き、接続・型の検査も通過
- 推測で書いた所: Pixel Processor の関数パラメータ ID（`perpixel`）、2本目以降の入力ピン名（`input:1`…）。違えば候補一覧を出して止まる
