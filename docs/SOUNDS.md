# 音を作る

鳴き声、足音、羽ばたき、攻撃の音などを、短い設定ファイルから作ります。録音した素材も外部のサービスも使いません。波形を計算で作るので、権利を気にせず配布できます。

Model Studioでは「音を付ける」に印を付けるだけです。Claudeが題材と動きに合わせて `sounds.yaml` を書き、「音」のタブで聞いて、言葉で修正できます。

```
python -m model_factory sound make asset sounds.yaml --out work/model    # OGG、確認用のWAVと絵、再生の時刻を書き出す
```

## sounds.yaml

```yaml
schemaVersion: 1
sounds:
  - id: roar                      # 低い咆哮
    seconds: 2.4
    variants: 2                   # 少しずつ違う録り直し。ゲームはどれかを選ぶ
    distance: 48                  # 聞こえる距離（ブロック）。普通は16
    echo: 0.3
    layers:
      - {use: voice, pitch: 75, to: 55, bend: 0.5, rough: 0.6, size: 4, mouth: oaao, attack: 0.15, release: 0.9}
      - {use: rumble, volume: 0.5}
      - {use: noise, low: 400, high: 2500, volume: 0.25, release: 1}
  - id: step
    seconds: 0.35
    variants: 3
    volume: 0.5
    layers:
      - {use: hit, material: dirt, size: 2}
      - {use: hit, material: bone, volume: 0.3, at: 0.03}
plays:
  - {clip: walk, at: "step_*", sound: step}      # 足が着くたび
  - {clip: roar, at: 0.3, sound: roar}           # 0.3秒の時点
voice: {ambient: roar, hurt: roar, death: roar}  # MOBにしたとき、自分から出す声
```

### 音全体

| 項目 | 意味 |
|---|---|
| `seconds` | 長さ。0.05から15 |
| `volume` | 0から1。足音は0.3から0.5、咆哮は1 |
| `variants` | 録り直しの数。何度も鳴る音は3 |
| `distance` | 聞こえる距離。大きな咆哮は48から64 |
| `echo` | 0から1。響く場所の大きさ |
| `drive` | 0から1。歪ませて荒々しくする |
| `note` | 何の音かの覚え書き。画面に出る |

### 層（`use`）

層の `volume` は、どの種類でも1で同じくらいの大きさになります。

| 名前 | 音 | 主な項目 |
|---|---|---|
| `voice` | 生き物の喉と口。うなり、咆哮、鳴き声、悲鳴 | `pitch` `to` `bend` `size` `rough` `breath` `bright` `mouth` `vibrato` |
| `tone` | 1つの澄んだ音。機械音、魔法、警告音 | `pitch` `to` `wave`（`sine` `triangle` `square` `saw`） |
| `noise` | 風、息、蒸気、砂 | `low` `high` `rough` |
| `whoosh` | 近づいて遠ざかる風切り音。羽ばたき、素振り | `low` `high` |
| `hit` | ものを打つ音。足音、衝突、噛みつき | `material`（`stone` `wood` `metal` `glass` `dirt` `bone` `flesh`） `size` `bright` |
| `rumble` | 腹に響く揺れ | `low` `high` |
| `crackle` | 火、骨、電気のはぜる音 | `density`（1秒あたりの数） `low` `high` |
| `chime` | 鐘、水晶、魔法の余韻 | `pitch` `bright` |

どの層にも `at`（始まる時刻）、`seconds`、`attack`（立ち上がり）、`release`（消え方）、`repeat` と `every`（繰り返しと間隔）があります。

### 声の作り方

| 生き物 | `pitch` | `size` | `rough` | `mouth` |
|---|---|---|---|---|
| 巨大な竜 | 45から80 | 4から7 | 0.5から0.9 | `oaao` |
| 狼くらい | 120から250 | 1.5 | 0.3から0.6 | `uaa` |
| 小鳥や虫 | 1500から4000 | 0.3 | 0から0.1 | `ii` |
| 幽霊 | 200から400 | 2 | 0 | `uou`、`vibrato: 0.5`、`breath: 0.7` |

- `pitch` は喉の高さ、`size` は体の大きさです。大きくするほど、同じ高さでも太い声になります。
- `mouth` は母音の並びです。`oa` は口を開き、`aon` は閉じます。
- `bend` は途中で高く（正）、または低く（負）なる量です。単位はオクターブです。
- 悲鳴は短くして `to` を `pitch` より高く、倒れる声は長くして `to` を低くします。

## ゲームでの鳴り方

- リソースパックの `assets/<MOD ID>.<モデル名>/` に音が入ります。モデルごとに分けるので、ほかの `sounds.json` とぶつかりません。
- `plays` は、当たり判定と同じ呼び出し（`hitboxes.tick`）で、動きに合わせて鳴ります。自分で書くコードはありません（[GUIDE.md](GUIDE.md) の4章）。
- `voice` は、MOBにしたとき（[MOB.md](MOB.md)）、鳴き声、痛がる声、倒れる声に使います。
- 遊ぶ人の音量設定では「敵対的な生き物」か「友好的な生き物」に入ります。

## できないこと

- 人の話し言葉や、特定の楽器、録音のような生々しさは作れません。Minecraftらしい素朴な音が得意です。
- **Claudeは音を聞けません。** 波形と高さの絵、長さ、大きさ、中心の高さの数値で確かめています。最後は耳で確かめて、画面から修正してください。
