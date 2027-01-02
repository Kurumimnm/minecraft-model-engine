# 骨格から動きを作る

骨のあるモデルに、待機、歩行、走行などの動きを付ける手順です。動きは `motion.yaml` という短いファイルに書きます。歩幅、速さ、時間は、書かなければ脚の長さと体の大きさから決まります。

## いちばん短い手順

```
python -m model_factory make statue.glb --rig auto --motion auto --forward -z --height 2
```

`statue_cuboid/` に次のものが加わります。

- `motions/`: 動きごとのGIF、姿勢の一覧 `motions.png`、まとめた動画 `motions.mp4`（動画は `ffmpeg` があるときだけ）
- `motion.yaml`: 動きのデータ。直して同じ `make` をもう一度実行すると反映される

変換済みのアセットに付けるときは次のとおりです。元のアセットは変えず、新しいフォルダーに書きます。

```
python -m model_factory animate suggest build/robot --out motion.yaml
python -m model_factory animate apply build/robot motion.yaml --out build/robot_moving
python -m model_factory animate film build/robot_moving --out film
```

設計データ（`design.yaml`）から作るときは、`motion: motion.yaml` と1行足します。できた `model.blend` には、同じ動きがActionとして入ります。Blenderで直して保存し、`generate --blend use` を実行すると、直した動きがそのまま使われます。

## 書き方

```yaml
schemaVersion: 1
style: {weight: 0.7, energy: 1.0}       # 全体の傾向。省略できる
clips:
  - {id: idle, type: idle}
  - {id: walk, type: walk, speed: 1.2}
  - {id: turn_left, type: turn, direction: left}
```

| `type` | 動き | 固有の設定 |
|---|---|---|
| `idle`, `breathe` | 呼吸、重心の移動、見回し。`breathe` は呼吸だけ | |
| `walk`, `run` | 歩行、走行。脚がなければ、長い体は体をくねらせ、ほかは滑るように進む | `speed`、`stride`、`gait`、`lift` |
| `turn` | その場での足踏み旋回 | `direction`、`degrees_per_second` |
| `fly` | 羽ばたき。静止時の翼の構えに関係なく、左右に開いて膜を水平に寝かせ、肩から動かす。先ほど遅れ、上げるときに畳む | `degrees` |
| `float` | 浮遊 | |
| `jump`, `land` | 踏み切りと着地。`jump` の最後の姿勢が `land` の最初の姿勢になる | `rise` |
| `periodic` | 関節を周期的に回す、動かす、伸び縮みさせる | `motions`、`plant`、`speed` |
| `keys` | 時刻ごとの姿勢を自分で書く | `keys`、`loop`、`plant`、`speed` |
| `retarget` | 別のアセットの動きを、この体に合わせて移す | `from` |

どの動きにも使える設定は次のとおりです。

| 設定 | 内容 |
|---|---|
| `duration` | 長さ（秒） |
| `weight` | 0が軽い、1が重い。重いほど着地が深く、遅くなる。省略すると体の高さで決まる |
| `energy` | 動きの大きさ。1が標準 |
| `follow` | 尾、布、耳、鎖が遅れて付いてくる量。0で止める |
| `layers` | 別の動きを重ねる（下の例） |
| `show`、`hide` | 骨を見せる、隠す（下の「形を変える」） |
| `events` | 足音などの合図。`{time: 0.5, name: step}`。歩行と着地には自動で入る |

歩き方（`gait`）は脚の数と速さで選ばれます。指定できるのは `bipedal`、`walk`、`trot`、`pace`、`gallop`、`hop`、`tripod` です。

### 形を変える

動きの中で、輪郭そのものを変えられます。丸まって転がる、膨らむ、伸びる、殻を閉じる、別の姿になる、といった動きは、次の3つを組み合わせて作ります。

| 書き方 | 内容 |
|---|---|
| `size`（`keys` の中） | 骨と、その骨が運ぶもの全部の大きさ。`1` が元、`0` で消え、`[x, y, z]` で方向ごと。つぶすときは `[1.15, 0.75, 1.15]` のように横を広げると、重さが出る |
| `size`（`periodic` の `motions`） | 周期的な伸び縮みの幅。`[0.08, -0.1, 0.08]` なら、横に8%広がるときに縦が10%縮む |
| `show` と `hide` | その動きの間だけ、骨を見せる、隠す。普段は隠しておく骨は、設計データの骨に `hidden: true`（設計データがなければ、このファイルの先頭に `hidden: [ball]`）と書く |

```yaml
clips:
  - {id: walk, type: walk, layers: [{use: squish, bones: shell}]}              # 歩きに、殻の弾みを重ねる
  - {id: squish, type: periodic, duration: 1, motions: [{bones: shell, size: [0.06, -0.08, 0.06], cycles: 2}]}
  - id: run                             # 速い移動は、球になって転がる。普段の体は隠す
    type: keys
    loop: true
    speed: 5                            # 秒速5ブロックで進む動きとして作る
    show: [ball]
    hide: [body]
    keys:
      - {time: 0, turn: {ball: [0, 0, 0]}}
      - {time: 0.6, ease: linear, turn: {ball: [-360, 0, 0]}}
  - id: curl                            # 間をつなぐ。体が縮みながら、球が現れる
    type: keys
    keys:
      - {time: 0, size: {body: 1, ball: 0}}
      - {time: 0.3, ease: quad_in, size: {body: [1.1, 0.8, 0.9], ball: 0}, turn: {head: [-70, 0, 0]}}
      - {time: 0.45, ease: linear, size: {body: 0, ball: 1.1}}
      - {time: 0.6, ease: back_out, size: {ball: 1}}
```

- 大きさは、その骨が運ぶ骨にも効きます。体だけをつぶして脚を残したいときは、体の箱を、脚の親とは別の骨に載せます。
- 前へ転がる回転は、x軸のマイナスです。地面を滑らないように、1回転の時間を「球の周の長さ ÷ 速さ」にします。
- `speed` は `keys` と `periodic` にも書けます。`manifest.json` の `animations.<名前>.made.speed` に入り、ゲーム側はその速さで動かします。
- 180度を超える回転には、`energy` を掛けません。
- 25%を超えて大きさが変わる骨は、めり込みと関節の検査から外します。動画で確かめてください。

### 一部の骨だけに重ねる

```yaml
  - {id: wave, type: periodic, duration: 1, motions: [{bones: arm_upper_r, axis: z, degrees: 30}]}
  - {id: walk_wave, type: walk, layers: [{use: wave, bones: "arm_*_r", mode: replace, weight: 1}]}
```

`mode: add` は元の動きに足します。重ねる動きのほうが長いときは、歩数を増やして両方が元の姿勢に戻る長さにします。

### 姿勢を自分で書く

```yaml
  - id: greet
    type: keys
    plant: true                         # 足は地面に付けたまま
    keys:
      - {time: 0, turn: {head: [0, 0, 0]}}
      - {time: 0.4, ease: back_out, turn: {head: [0, 30, 0]}, reach: {arm_upper_r: [0, 0.4, -0.2]}}
```

- `turn` は休止姿勢からの回転（度）。軸はモデルの右、上、後ろで、骨の向きには左右されません。
- `move` は休止位置からの移動（ブロック）。
- `reach` は手先や足先を動かす量（ブロック）。途中の関節の角度は自動で決まります（IK）。
- `ease` は、その姿勢へ向かう速さの変わり方です。`linear`、`step`、`sine`、`quad_in/out`、`cubic`、`cubic_in/out`、`expo_in/out`、`back_in/out`、`bounce`、`elastic` があります。

### 別のモデルの動きを使う

```yaml
  - {id: walk, type: retarget, from: {asset: ../other/asset, clip: walk}}
```

足は、脚の長さの比に合わせた歩幅で地面に付きます。骨の対応が違うときは、`from` に `map: {相手の骨: こちらの骨}` を書きます。

### 骨の役割が違って読まれたとき

`animate suggest` が書くファイルの先頭に、どの骨を脚や腕と見たかが出ます。違っていたら書き足します。

```yaml
limbs: [{type: arm, bones: [front_upper_l, front_lower_l]}]
```

## ゲームで使う

結果は今までと同じ形式のクリップです。`manifest.json` の `animations.walk.made.speed` が、足が滑らない移動速度（ブロック毎秒）です。この値を `Locomotion` の `stride` に渡すと、移動の速さに足の運びが合います。`turn` も同様に `degrees_per_second` を参照してください。

移動そのものはゲーム側が行います。`jump` は踏み切った姿勢で終わるので、空中ではそのまま保ち、着いたら `land` を再生します。動きの間のつなぎは、ゲーム側の既存のクロスフェードが行います。

## 確認する内容

作った動きは、`motion` コマンドと同じ検査（関節の開き、めり込み、急な回転、ループの継ぎ目）に加えて、足の滑りと沈み込みを測ります。めり込みや急な回転があると、動きを少しずつ小さくして作り直し、小さくした割合を警告に出します。それでも残った問題は、終了コード10と `reasons` で知らせます。自分で書いた `periodic`、`keys`、`retarget` は勝手に小さくしません。
