# 骨のないモデルに骨を付ける

画像から3Dを作る道具の出力のように、骨のないモデルへ骨格を足す手順です。骨のあるモデルはそのまま読めるので、この作業は要りません。

## いちばん短い手順

```
python -m model_factory make statue.glb --rig auto --forward -z --height 2
```

`statue_cuboid/` に、骨の付いたモデルと、次の2つができます。

- `rig.png`: 骨ごとに色分けした絵。白い丸が関節、桃色の十字がソケット
- `rig.yaml`: 骨格のデータ。関節がずれていたら直して、同じ `make` をもう一度実行する

骨格だけを先に作るときは次のとおりです。

```
python -m model_factory rig suggest statue.glb --forward -z          # statue.rig.yaml と statue.rig.png
python -m model_factory rig check statue.glb statue.rig.yaml --forward -z --picture check.png
```

できた `rig.yaml` は、変換設定に `rig: statue.rig.yaml` と書いて使います。

## 型

| `--template` | 向いているもの | できる骨 |
|---|---|---|
| `auto` | 形から選ぶ（既定） | |
| `biped` | 二本足 | 腰、胸、首、頭、腕、脚、足先 |
| `quadruped` | 四本足 | 胴、首、頭、前脚、後脚、尾。翼があれば翼も |
| `multiped` | 五本以上の脚 | 脚を前から `leg1`、`leg2` と数える |
| `flyer` | 翼で飛ぶもの | 翼を最大3節、頭、尾、脚 |
| `serpent` | 蛇のように長いもの | 中央から頭と尾へ、同じ長さの骨 |
| `chain` | 片方が固定された触手や鎖 | 根元から同じ長さの骨 |
| `machine` | 部品が分かれた機械 | 部品ごとに1本。回転の中心は、親の部品と触れている所 |
| `simple` | 動かさないもの | 全体で1本 |

`--spine` は胴、`--segments` は尾や翼、長い体の骨の数です。型にない骨格は、`rig.yaml` に自由に書けます。

## 手で直す

位置はブロック単位で、上が+Y、正面が-Z、モデル自身の左（`l`）が-Xです。全項目は [rig.schema.json](../schemas/model_engine/v1/rig.schema.json) にあります。

```yaml
schemaVersion: 1
bones:
  - {id: root, pivot: [0, 0, 0], carries: false}                 # ほかの骨を動かすだけで、面は持たない
  - {id: body, parent: root, pivot: [0, 0.7, 0], tail: [0, 1.4, 0]}
  - {id: arm_l, parent: body, pivot: [-0.4, 1.3, 0], tail: [-0.4, 0.8, 0], cut: [0, -1, 0], mirror: true}   # 右腕も作る
sockets:
  - {id: hand_l, bone: arm_l, at: [-0.4, 0.75, 0], mirror: true}
assign:                                                          # 割り当ての手直し。後に書いたものが勝つ
  - {bone: body, nodes: ["cloak*"]}
  - {bone: arm_l, box: [[-0.6, 0.7, -0.2], [-0.3, 1.3, 0.2]]}
rigid: ["buckle*"]                                               # 途中で切らず、1つの骨に従わせる部品
```

- `pivot` は関節、`tail` はその骨が受け持つ先端です。曲がった部位は `via` で途中の点を書きます。
- `cut` は親から切り離す向きです。書かなければ、前後の骨の向きの中間で切ります。
- 直方体は曲がらず、1つの骨に従います。`mesh: true` で残した部位だけ、関節の前後で滑らかに曲がります（幅は `blend`）。
- 高さを変えたモデルには、骨格も同じ比率で合わせます。形が違うモデルには使えず、エラーになります。

## 設計データ（design.yaml）に付ける

```
python -m model_factory rig suggest design.yaml        # design.rigged.yaml に bones と sockets を書き足す
```

元の設計データは変えません。1つの部位が複数の骨にまたがるときは、どれに従わせたかを警告に出します。`repeat` で複数の脚をまとめて作った部位は、脚ごとに分けて書いてください。

## 自動では分からないもの

- 1つの面につながったモデルで、胴に密着した腕。見つからないことを警告に出します。
- 太さより短い手足や頭。胴の一部として扱います。
- 手の指、角、耳、かぎ爪。付いている部位と一緒に動きます。

このような骨は、`rig.yaml` に関節の位置を書き足してください。
