# sd

Substance Designer の表現をスクリプトで組み立てて集めるリポジトリ。
各表現は「SD でグラフを生成する Python」と、必要に応じて「SD の外で素材やプレビューを作る Python」を持つ。

## 構成

```
lib/
  sdkit.py                 共通ヘルパー（ノード配置・接続・パラメータ設定・ライブラリ検索）
expressions/
  <name>/
    build_sd.py            SD の Python Editor で実行 → グラフ生成
    gen_*.py               （任意）SD の外で height などの素材とプレビューを作る
    preview.png
    README.md              狙い・ノード構成・調整パラメータ・検証状況
```

## 使い方

1. Substance Designer > Windows > Python Editor で `expressions/<name>/build_sd.py` を開いて Run
2. 新しいパッケージにグラフができるので、確認して保存
3. コンソールの `[WARN]` は「ID が合わずスキップしたパラメータ／ピン」。候補一覧が出るので直す

## 表現一覧

| 名前 | 内容 | SD 検証 |
|---|---|---|
| [crumpled_sticker](expressions/crumpled_sticker/) | くしゃくしゃのステッカー／紙のシワ（height は Python で生成） | 未 |
| [gesso_stroke](expressions/gesso_stroke/) | ジェッソを刷毛で厚く塗った跡（輪を描く折り返し・重なり・下地のシワ。height は Python で生成） | 未 |

## 新しい表現を追加するとき

- `expressions/<name>/` を作り、`build_sd.py`・`preview.png`・`README.md` を揃える
- 共通で使える処理は `lib/sdkit.py` に寄せる
- SD で実行して `[WARN]` が出なくなったら、表の「SD 検証」を「済（SD バージョン）」にする
