# paint_layers

重ね塗り抽象画の「重ねる前の素材」8種。Uniform Color と Pixel Processor だけで組む（ライブラリノード・画像・sdkit.py は不要）。

![textures](preview.png)

上段: slab 厚塗り面 / drybrush かすれ筋 / scrape 削り・剥がれ / glaze 薄塗り
下段: impasto 厚盛り / ridge 稜線 / splatter 飛沫 / ground 下地

![composite](preview_composite.png)

8種だけを通常のアルファ合成で重ねた例（`compose_demo.py`）。

## 使い方

1. SD の Python Editor で `build_sd.py` を Run → 8グラフ入りのパッケージができる
2. スライダーと「色A」「色B」ノードを変え、`color`（RGBA 8bit、ストレートアルファ）を書き出して重ねる
3. 厚みから法線などを作るときは `height`（16bit）を使う

まず1つだけ試すなら冒頭の `ONLY = ["slab"]`。重いときは `SIZE_LOG2 = 10`。

## ノード構成（8グラフ共通）

```
1 乱数 ─┬→ 2 筋・布目・まだら ─→ 3 形と厚み ─┬→ 4 色と陰影 → color
        └────────────────────→      │        └→ 5 厚み書き出し → height
                          色A・色B（Uniform）→ 4
```

素材の違いは「3 形と厚み」の式だけ（`shape_*` 関数）。

## スライダー

| ID | 意味 |
|---|---|
| `seed` | 形。整数で変える |
| `dir` | 筋の向き（0=縦 1=横） |
| `grain` | きめの大きさ |
| `width` / `height` | 塗りの大きさ（画像を引き伸ばさず、ここで縦横比を変えると筋が崩れない） |
| `dry` | かすれ・薄れ・剥がれの量 |
| `rough` / `thick` | 縁の荒れ／盛り上がり |
| `line` / `residue` | 稜線の太さ／0=盛り上がった線 1=汚れの線 |
| `amount` / `drop` | 飛沫の多さ／大きさ |
| `light` | 焼き込む陰影の強さ（光は左上から。回転して使うときは 0 にして height から陰影を作る） |

## SD の外での画像化

`python simulate.py`（numpy, opencv-python, gcc が必要）。
式を書き写すのではなく、`build_sd.py` が組んだノードを疑似 SD で受け取り、そのまま計算する。
素材の PNG は `out/`、一覧は `textures.png`、重ねた例（`compose_demo.py`）は `composite.png` に出る。大きいのでリポジトリには入れず、縮小版だけを `preview*.png` として置く。

## 検証状況

- SD 上では未実行。疑似 SD では全グラフが最後まで動き、接続・型の検査も通過
- 推測で書いた所: Pixel Processor の関数パラメータ ID（`perpixel`）、2本目以降の入力ピン名（`input:1`…）。違えば候補一覧を出して止まる
- 「2」「3」は関数ノードが1000〜2000個あり、SD での生成・計算時間は未計測
