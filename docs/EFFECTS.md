# エフェクトを付ける

炎、煙、光線、衝撃波などを、短い文章か設定ファイルから作ります。できるものは、ゲームにすでにあるエフェクトと時間軸のファイルです。ダメージや攻撃の判断は含みません。

![ゲーム内での表示](images/stage14-ingame.png)

## 手順

```
python -m model_factory effect suggest asset --text "歩くときは足元から土ぼこりが舞う。着地で大きな衝撃波と瓦礫" --out effects.yaml
python -m model_factory effect make asset effects.yaml --out fx      # エフェクト、画像、時間軸を書き出す
python -m model_factory effect film asset fx --out films             # 動きと合わせたGIFと動画
```

1. `suggest` が文章から `effects.yaml` を下書きします。`--text` を省くと、短い見本を書きます。
2. `effects.yaml` を直します。Claude Codeに「もっと激しく」「炉心は青く」と頼んで直してもらうこともできます。
3. `make` で書き出します。`fx` はリソースパックとデータパックを兼ねたフォルダーです。
4. `film` で見ます。ゲームと同じ計算式で描くので、粒の位置と色がゲームと一致します。

設計データから作る場合は、`design.yaml` に `effects: effects.yaml` と書けば `generate` が全部行い、`pack/` にも入れます。

## 文章の書き方

`suggest` は、決まった言葉を拾うだけの仕組みです。外部のAIは使いません。**分からなかった言葉は、警告とファイルの先頭に「Not understood」として残り、勝手に補いません。**

| 書けること | 例 |
|---|---|
| 種類 | 炎、煙、湯気、火花、火の粉、光る、オーラ、土ぼこり、瓦礫、爆発、光線、輪、衝撃波、稲妻、軌跡、残像、魔法陣、集まる、閃光、画面が揺れる |
| 色、大きさ、量、速さ | 赤、水色、`#ffb347`、大きな、小さな、激しく、うっすら、ゆっくり |
| いつ | 歩く、走る、着地、待機など（その動きがモデルにあるとき）、足元、最後に、1秒後 |
| どこから | ソケットの名前（`coreから`、`from core`）。`lamp` と書くと `lamp_l` と `lamp_r` の両方 |
| 長さ、向き | 2秒、5ブロック、半径3ブロック、前方へ、上へ |

英語でも書けます。色や大きさは、かかる言葉の前に置いてください。細かい指定は、次のファイルで書くほうが確実です。

## effects.yaml

```yaml
schemaVersion: 1
style: {size: 1, amount: 1}          # 全体の既定。省略できる
effects:
  - id: heavy_landing
    layers:
      - {use: shockwave, size: 0.7}
      - {use: dust, size: 1.6, amount: 2}
      - {use: debris, color: "#77695c"}
      - {use: shake}
timelines:
  - id: land                         # 動きと同じ時間軸に並ぶ
    clip: land
    events:
      - {at: land, effect: heavy_landing}
```

### 部品（`use`）

| 分類 | 名前 |
|---|---|
| 燃える、漂う | `fire` `smoke` `steam` `embers`（火の粉） `motes`（光の粒） `aura` |
| 光 | `glow` `beam` `lightning` `flash` `circle`（魔法陣） `gather`（集まる光） |
| 衝撃 | `burst` `shockwave` `ring` `sparks` `dust` `debris` `shake`（画面の揺れ） |
| 動きの跡 | `trail`（軌跡） `afterimage`（残像） |

どの部品も `color`（1色か、熱い側から4色まで）、`size`、`amount`、`speed`、`seconds`、`start`、`offset`、`direction` を変えられます。`size`、`amount`、`speed` は標準に対する倍率です。`beam` と `lightning` には `length`（ブロック）もあります。意味のない指定は誤りとして止めます。

部品で足りないときは、`use` の代わりに [vfx.schema.json](../schemas/model_engine/v1/vfx.schema.json) の層をそのまま書けます。`texture` には `soft` `flame` `puff` `spark` `glyph` か、自分の画像（`mymod:textures/vfx/x.png`）を指定します。

### 時間と場所

| 項目 | 意味 |
|---|---|
| `at` | 秒、`start`、`end`、または動きの合図の名前。`step_*` は全部の足 |
| `delay` | 合図から何秒後か |
| `socket` | 付いていくソケット。`smoke_*` のように複数も選べる |
| `where: foot` | 足をついた場所に残る。`step_*` と使う |
| `where: self` / `follow` / `target` | その場に残る（既定）、本体に付いていく、相手の位置 |
| 時間軸の `seconds` | 動きより長くすると、ループする動きを繰り返す |

`trail` は動いている部分の跡なので、よく動く骨のソケットに付けてください。

## 手で直したファイル

書き出した `.vfx.json`、画像、時間軸を直接直した場合、次の `make` はそのファイルを**上書きせず**、名前を知らせます。`--force` を付けると作り直しますが、直した版も `.old1` として残ります。

## MODに入れる

`fx/assets` と `fx/data` を `src/main/resources` にコピーし、サーバー側で開始します。`python -m model_factory deploy` でも入れられます（[PIPELINE.md](PIPELINE.md)）。

```java
Timelines.start(entity, Identifier.fromNamespaceAndPath("mymod", "statue/land"), Target.NONE, listener);
```

時間軸に `damage_window_start` などを足せば、当たり判定の時刻もここに書けます。判定そのものは自分のMODで行います。

## 知っておくこと

- 1秒は20ティックなので、合図の時刻は最大0.025秒ずれます。
- 同時に出る粒が600を超えると警告します。多人数で使うエフェクトは `amount` を下げてください。
- プレビューは、霧、ブロックでの遮り、昼の空の明るさを再現しません。加算の光は昼の空では薄く見えます。
- `shake` と `flash` は、遊ぶ人の設定で弱めたり消したりできます。
