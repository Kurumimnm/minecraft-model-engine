# 使い方ガイド

自分のモデルを用意し、変換してゲーム内で確認し、自分のMODから使うまでの手順です。
手順は2026-12-30に、同梱の見本 [examples/mymod](../examples/mymod) を使ってLinuxで確かめました。コマンドはMacとLinux用です。Windowsでは `./gradlew` を `gradlew.bat`、`source .venv/bin/activate` を `.venv\Scripts\activate` に読み替えてください（未確認）。

```
原型（.glb） → 変換 → リソースパックで確認 → 自分のMODに入れる → 動き・エフェクトをつなぐ
```

3Dモデルを自然なMinecraftのモデルに作り直す場合は [PIPELINE.md](PIPELINE.md) を見てください。このガイドの変換は、元の形をなぞる方式です。

画像や文章から原型を作ってもらう場合は [設計データの書き方](DESIGN.md) を見てください。`generate` が原型、変換、リソースパックまでを一度に作るので、このガイドの3から続けられます。

画面だけで作る方法は [STUDIO.md](STUDIO.md) にあります。

## 0. 準備

- Java 25、Python 3.11以上、このリポジトリ
- 原型を作るソフト。Blenderなど、`.glb` で書き出せるもの

### いちばん簡単な方法（Windows / Mac）

先に [Python](https://www.python.org/downloads/) 3.11以上を入れます（確認済みの版は3.13）。Macに最初から入っているPythonは古いため使えません。

そのあと、リポジトリのフォルダーにある変換ファイルを使います。初回だけ、ほかの必要な部品を自動で入れます（ネット接続が必要）。

- Windows: モデルを `convert-model.bat` にドラッグします。
- Mac: `convert-model.command` をダブルクリックし、開いた画面にモデルをドラッグしてEnterを押します。「開発元を確認できない」と出たら、右クリックして「開く」を選びます。

品質と高さを答えると、モデルの隣の `<モデル名>_cuboid` フォルダーに次のものができます。

| 中身 | 使い道 |
|---|---|
| `asset/preview/quality.png` | 原型との比較。最初に見る |
| `pack/` | そのまま `resourcepacks` に入れられるリソースパック。IDは `local:<モデル名>` |
| `*.bbmodel` | Blockbenchで仕上げるとき |
| `config.yaml` | 設定。直してもう一度変換すると反映される |

変換は自分のPCの中だけで行い、モデルを外へ送りません。以下は、コマンドで細かく進める場合の手順です。

### コマンドで使う場合

リポジトリのフォルダーで、変換ツールを1回だけ入れます。

```
python3 -m venv .venv
source .venv/bin/activate
pip install -e tools/model_factory
```

新しいターミナルを開いたときは、`source .venv/bin/activate` だけをもう一度実行します。

## 1. 原型を用意する

Blenderなどで作り、`.glb` で書き出します。`.gltf`、`.obj`、`.blend` も読めます（`.obj` には骨と動きがありません）。

| 決まり | 理由 |
|---|---|
| 1単位 = 1ブロック | 違うときは設定の `scale` か `target_height` で合わせる |
| 動かす部位は別のオブジェクトか骨に分ける | 部位と骨の境目で直方体が分かれる |
| 動きには `idle`、`move` など名前を付ける | その名前がゲーム内のクリップ名になる |
| 武器や発射口の位置に `socket_名前` の空オブジェクトを置く | `socket_lamp` はSocket `lamp` になり、エフェクトや別モデルを付けられる |
| 光らせる面は材質の発光（Emission）にする | 暗い場所でも光る |

骨のないモデルには、`make` に `--rig auto` を付けると自動で骨が入ります（[RIG.md](RIG.md)）。続けて `--motion auto` を付けると、待機や歩行などの動きも入ります（[MOTION.md](MOTION.md)）。

原型がまだなければ、見本の `examples/mymod/prototype/robot.glb` で以降の手順を試せます。

## 2. 変換する

```
python -m model_factory inspect examples/mymod/prototype/robot.glb --write-config robot.yaml --picture robot_parts.png > robot.txt
```

`robot_parts.png` に、自動で分かれた部位と名前が出ます。角や爪などの細い部分は別の部位になり、部位ごとの細かさも決まっています。

`robot.yaml` を開き、少なくとも次の2つを直します。

```yaml
id: mymod:robot       # 自分のMOD ID : モデル名（小文字）
input:
  forward: -z         # 原型の正面の向き。見本は -z
```

```
python -m model_factory convert examples/mymod/prototype/robot.glb --config robot.yaml --out build/robot
python -m model_factory validate build/robot
```

`build/robot/preview/` の `*_compare.png` を見ます。左が原型、中央が結果、右が差分です。赤は欠け、青ははみ出しです。

| 気になる点 | 直す設定 |
|---|---|
| 形が粗い | その部位の `resolution` を小さく（例 `0.0625`）、`max_cuboids` を大きく |
| 直方体が多すぎる | `resolution` か `cuboid_cost` を大きく |
| 布など曲がる部位が硬い | `mode: hybrid` にして、その部位だけ `mesh: true` |
| 遠くのモデルを軽くしたい | `lods: [{pixels: 160, detail: 2}, {pixels: 60, detail: 4}]` |

設定を変えたら、`convert` に `--force` を付けて作り直します。終了コード10は、作れたものの品質の基準に届かなかった印で、理由は `build/robot/manifest.json` の `reasons` にあります。全設定は[変換ツールの説明](../tools/model_factory/README.md)にあります。

`preview/quality.png` では、動いている姿勢と細部の拡大も原型と見比べられます。骨のない一体型のモデル（AI生成など）も変換できますが、動かすには骨と動きが必要です（上の `--rig auto --motion auto`）。

### Blockbenchで仕上げる場合

```
python -m model_factory export build/robot --format bbmodel --out robot.bbmodel
```

Blockbenchで形、色、動きを直し、**Ctrl+Alt+S（File → Save Project）** で保存して取り込みます。Ctrl+Sの場合は、画像を別に保存するか聞かれたら「Skip」を選びます。骨と動きは保たれます。

```
python -m model_factory apply build/robot robot.bbmodel --out build/robot_edited
```

原型を後から直した場合は、`robot.yaml` に次を足して変換し直すと、手で直した部位と動きが残ります。

```yaml
manual: {asset: build/robot_edited}     # この設定ファイルから見た場所
```

## 3. ゲーム内で見る

MODを作らなくても、リソースパックとして見られます。次の形に置きます。

```
run/resourcepacks/mypack/pack.mcmeta
run/resourcepacks/mypack/assets/mymod/model_engine/robot/   ← build/robot の model.json、textures、animations
```

`pack.mcmeta` の中身:

```json
{"pack": {"description": "mypack", "min_format": 65, "max_format": 9999}}
```

LODを使うときは `lod1`、`lod2` フォルダーも入れます。`preview`、`editable`、`manifest.json` はゲームでは不要です。

1. `./gradlew runClient` で起動し、設定のリソースパックで `mypack` を有効にします。
2. ワールドに入り、`/modelviewer mymod:robot` と入力します。
3. 黄色い矢印がモデルの正面を向いているか見ます。逆なら設定の `forward` を変えて変換し直します。
4. 変換し直したらファイルを入れ替え、F3+Tで読み込み直します。

紫と黒の立方体が出たら、IDの間違いかファイルの不備です。理由は `run/logs/latest.log` に出ます。ビューアの操作は[段階7の報告](stage-7-report.md)にあります。

## 4. 自分のMODから使う

できたモデルをMODのフォルダーへ入れる作業は `python -m model_factory deploy <結果のフォルダー> <MODのフォルダー>` でもできます（[PIPELINE.md](PIPELINE.md)）。

見本の `examples/mymod` は、そのまま動く小さなMODです。新しく作るならこのフォルダーを複製します。

```
./gradlew build
mkdir -p examples/mymod/libs
cp build/libs/model_engine-0.1.0.jar examples/mymod/libs/
cd examples/mymod
./gradlew runClient
```

チートを許可したワールドで `/summon mymod:robot` と入力するとモデルが出ます。右クリックすると、動きとエフェクトが始まります。

既存のMODに組み込むときに必要なのは次の4つです。

1. **`build.gradle`** に `implementation files('libs/model_engine-0.1.0.jar')`。
2. **`neoforge.mods.toml`** に `model_engine` への依存。
3. **モデル** を `src/main/resources/assets/<MOD ID>/model_engine/<モデル名>/` に置く。
4. **描画クラス** を `ModelEntityRenderer` から作り、Entityに登録する。

```java
static final class RobotRenderer extends ModelEntityRenderer<Robot> {
    @Override
    protected Identifier model(Robot entity) {
        return Identifier.fromNamespaceAndPath("mymod", "robot");
    }

    @Override
    protected void animate(Robot entity, ModelInstance model, float partialTick) {
        double now = age(entity, partialTick);
        model.animator().play("idle", now, 0.25f);      // クリップ名、時刻、切り替えの秒数
        model.animator().apply(now, model.pose());
    }
    // コンストラクターは省略
}
```

全体は [MyModClient.java](../examples/mymod/src/main/java/com/example/mymod/MyModClient.java) にあります。見本では `Locomotion` を使い、移動の速さに合わせて待機と移動を切り替えています。

遊ぶときは、エンジンのjarと自分のMODのjarを両方 `mods` に入れます。

### 当たり判定を付ける

モデルを作ると、形と動きから当たり判定のデータ（`hitbox.json`）も自動でできます。頭、体、脚などの部位ごとに箱があり、歩く、転がる、翼を広げるといった動きに付いていきます。別の姿に変わる動きでは、そのとき見えている姿の箱だけに当たります。剣、矢、右クリックは、この箱に当たります。

ファイルは `assets/<MOD ID>/model_engine/<モデル名>/` と `data/<MOD ID>/model_engine/<モデル名>/` の両方に同じものを置きます（`assets` は照準、`data` はダメージの判定に使います）。`deploy` は両方に置きます。Entityには次を書きます。

```java
public class Beast extends Monster implements Hittable {
    private final ModelHitboxes hitboxes = new ModelHitboxes(this, MODEL);

    @Override public ModelHitboxes hitboxes() { return hitboxes; }
    @Override public boolean isPickable() { return !hitboxes.isReady(); }   // 足元の箱ではなく、部位に当てる

    @Override
    public void tick() {
        super.tick();
        hitboxes.tick(STEPS, 1);        // 描画で使う Locomotion と、描画の大きさ。サーバーとクライアントの両方で呼ぶ
    }

    @Override                           // 壁や穴にぶつかる箱も、モデルに合わせる
    protected EntityDimensions getDefaultDimensions(Pose pose) {
        return ModelHitboxes.dimensions(this, MODEL, super.getDefaultDimensions(pose));
    }

    @Override                           // 省略できる。部位ごとにダメージを変えるとき
    public boolean hurtPart(ServerLevel level, String part, DamageSource source, float damage) {
        return hurtServer(level, source, part.equals("head") ? damage * 2 : damage);
    }
}
```

- 動きを自分で選んでいるなら `hitboxes.tick("run", 秒, 1)` のように、動きの名前と時刻を渡します。`Timelines` で始めた動きには、何も書かなくても合わせます。
- **攻撃する側**にも使えます。`damage_window_start` から `damage_window_end` の間、毎tick `hitboxes.touching(part -> part.startsWith("head"))` を呼ぶと、その部位に触れている相手が返ります。同じ相手に何度も当てないための記録と、ダメージは、自分のMODで書きます。
- モデルを1倍以外の大きさで描くときは、`tick` の最後の数字を描画の大きさに変え、`getDefaultDimensions` の結果にも `.scale(大きさ)` を付けます。
- F3+B（Macは fn+F3+B）で、部位の箱が緑の線で見えます。部位の名前は `hitbox.json` の `parts` にあります。
- 箱はいつもブロックの向きにそろっています（Minecraftの決まりです）。斜めを向いた部位では、見た目より少し大きくなります。
- 武器のダメージ、ノックバック、火属性は本体に伝わります。弓の「パンチ」によるノックバックだけは効きません。爆発は本体の箱で1回だけ受けます。
- 乗ったり、押し返したりする固い体にはなりません。

### 生きたMOBにする、音を鳴らす

体力、速さ、攻撃、首の向き、足の接地まで付いたMOBは、自動で作れます。Javaのクラスとスポーンエッグも `deploy` が置きます。[MOB.md](MOB.md) を見てください。

音は `sounds.yaml` から作り、`hitboxes.tick` が動きに合わせて鳴らします。[SOUNDS.md](SOUNDS.md) を見てください。

## 5. エフェクトと時間軸を付ける

文章や短い設定から作る方法は [EFFECTS.md](EFFECTS.md) にあります。ここでは、できあがるファイルの中身を説明します。

エフェクト（見た目）と時間軸（いつ何が起きるか）は別のファイルです。

`assets/mymod/model_engine/spark.vfx.json`

```json
{"schemaVersion": 1, "id": "mymod:spark", "layers": [
  {"type": "ring", "duration": 0.6, "blend": "translucent", "align": "world",
   "radius": [[0, 0.3], [1, 3]], "width": [[0, 0.4], [1, 0.05]],
   "color": [[0, "#ffffff"], [1, "#ff7a0000"]]}]}
```

`data/mymod/model_engine/show.timeline.json`（20 tick = 1秒）

```json
{"schemaVersion": 1, "id": "mymod:show", "durationTicks": 60, "events": [
  {"tick": 0,  "type": "animation", "clip": "turn"},
  {"tick": 10, "type": "vfx", "effect": "mymod:spark", "socket": "lamp"},
  {"tick": 12, "type": "damage_window_start"},
  {"tick": 30, "type": "damage_window_end"}]}
```

サーバー側で開始します。

```java
Timelines.start(entity, Identifier.fromNamespaceAndPath("mymod", "show"), Target.NONE, listener);
```

`listener` に、`damage_window_start` などの通知が時間どおりに届きます。**エンジンはダメージを与えません。** 当たり判定とダメージは、通知を受けた自分のMODで書きます。書き方は [Robot.java](../examples/mymod/src/main/java/com/example/mymod/Robot.java) を見てください。

ファイルは `python -m model_factory validate <ファイル>` で検査できます。昼に見せたい層は `"blend": "translucent"`、夜に光らせたい層は既定の加算が向きます。種類と項目は[段階6の報告](stage-6-report.md)と[スキーマ](../schemas/model_engine/v1/vfx.schema.json)にあります。

ゲームを開いたままの更新は、モデルとエフェクトがF3+T、時間軸が `/reload` です。

## まだできないこと

- エフェクトを画面上で編集するエディターはありません。`effects.yaml` を書き、GIFで確かめます（[EFFECTS.md](EFFECTS.md)）。
- ゲームの実行中のIK（地形への足合わせ）、視線追従、動きの重ね合わせ、布の物理計算はありません。IKと重ね合わせは、動きを作るときに使えます（[MOTION.md](MOTION.md)）。
- MOBの自然な湧きと落とし物は作りません。MODの側で決めます。
- 武器や防具など、アイテムとしての表示クラスはありません。用意してあるのはEntity用です。
- Mavenなどでの配布はしていません。jarを直接置きます。

## 実際のPCでの確認

Java 25があれば、次の1行で確認できます。Pythonもワールドもいりません。Minecraftが起動し、約2分で撮影と計測を終えて自動で閉じます。その間はウィンドウを最小化しないでください。

```
gradlew.bat gpuCheck        # Windows。MacとLinuxは ./gradlew gpuCheck
```

結果は `build/gpu-check.zip` に入ります。中身は、GPUとドライバーの名前、OS、MODの一覧、フレーム時間、撮影した画像です。

## 未確認

- Windows、RTX 5070 TiのPC、シェーダーMOD
- 通常のランチャーで `mods` に2つのjarを入れた起動（開発環境からの起動だけ確認）
- Tripo AIの実際の出力。骨のない一体型メッシュは、似せて作ったもので確認しています
- Windows版とmacOS版のBlockbench（Linux用の公式版で確認。[報告](stage-16-report.md)）
