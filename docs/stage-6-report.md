# 段階6の結果: エフェクトと時間軸

確認日: 2026-12-30（日本時間）。Minecraft 26.3、NeoForge 26.3.0.100、Java 25。

![ゲーム内の画像](images/stage6-in-game.png)

左上から順に、溜め、ビーム、着弾、対象への照射、稲妻、軌跡。すべて試験用の抽象的なデータです。

## ファイル

| ファイル | 読む側 | 内容 |
|---|---|---|
| `assets/<ns>/model_engine/<path>.vfx.json` | クライアント | 見た目だけ。ダメージや移動は書けない |
| `data/<ns>/model_engine/<path>.timeline.json` | サーバー | 何tick目に何が起きるか |

エフェクトは層の集まりです。種類は `emitter`、`trail`、`beam`、`ring`、`shockwave`、`lightning`、`decal`、`camera_shake`、`flash` です。色、寿命、幅、速度、曲線、合成方法、乱数の系列をデータで決めます。項目の一覧は [vfx.schema.json](../schemas/model_engine/v1/vfx.schema.json) と [timeline.schema.json](../schemas/model_engine/v1/timeline.schema.json) にあります。

```json
{"schemaVersion": 1, "durationTicks": 120, "events": [
  {"tick": 0,  "type": "animation", "clip": "charge"},
  {"tick": 0,  "type": "vfx", "effect": "example:circle", "place": "self", "durationTicks": 80},
  {"tick": 48, "type": "vfx", "effect": "example:beam", "socket": "lamp"},
  {"tick": 50, "type": "damage_window_start"},
  {"tick": 80, "type": "damage_window_end"}]}
```

`place` は `follow`（持ち主かSocketに追従）、`self`、`target`（そのtickの位置に固定）から選びます。

ファイルの検査は次のコマンドです。

```
model-factory validate path/to/file.vfx.json
```

## コードからの使い方

```java
// サーバー側。判定の中身は listener が決める
Timelines.Running run = Timelines.start(entity, timelineId, new Target(player.getId(), null), listener);
run.run().isOpen("main");   // いま判定が有効か
run.interrupt();            // 判定を閉じ、見た目を消す
Timelines.play(level, position, yaw, effectId, durationTicks, seed, Target.NONE); // 場所に固定
```

## 決めたこと

- **判定はサーバーだけ**が持ちます。クライアントへ送るのは見た目の情報だけで、ダメージ判定の開始と終了は含みません。
- **判定は必ず閉じます。** 中断、死亡、消滅、ディメンション移動でも終了イベントが1回だけ届きます。終わりのない判定が書かれたファイルは読み込み時に拒否します。
- **見た目は時刻と乱数の種から計算します。** そのため、途中参加でも通信が遅れても同じ場面が見えます。
- 同じ開始通知が何度届いても1回だけ表示します。
- 1体が同時に実行できる時間軸は1つです。新しく始めると前のものは中断します。
- 画面揺れ、画面の色変化、粒子の量は `config/model_engine-client.toml` で0から1まで調整でき、0で無効です。

## 確認結果

| 確認 | 結果 |
|---|---|
| Java単体テスト | 101件成功（うち41件が段階6） |
| Pythonのテスト | 133件成功（うち24件が段階6） |
| 既存モデルの画像照合 | 65枚すべて一致 |
| 開始通知の重複 | 送り直した前後の画像が完全に一致 |
| 途中参加 | 溜めからビームへ移った場面で再接続し、同じ場面を表示。違いは下記の制限だけ |
| 通信遅延150〜600ms | 同じ時刻の画像とほぼ一致（差は112画素） |
| 中断、死亡、持ち主のディメンション移動、プレイヤーのディメンション移動 | どれも表示が残らない |
| 遠くへ離れて戻る | 途中から表示を再開 |
| 表示中のリソース再読み込み | 表示が続く |
| 「透明度の改善」設定のオンとオフ | どちらも正しく表示 |

## 制限と未確認

- 途中参加した人には、**動いている持ち主**が参加前に残した粒子と軌跡が見えません。持ち主の過去の位置を送っていないためです。場所に固定したエフェクトでは起きません。
- 加算合成の光は、昼の明るい空を背景にすると白く薄く見えます。昼に目立たせたい層は `translucent` を使います。
- 粒子は周囲の明るさの影響を受けず、ブロックにも当たりません。
- `decal` はブロックの上面だけに貼り付き、側面には付きません。
- 音は扱いません。
- 実際のGPU、Windows、シェーダーMODは未確認です。
- Photonなど外部のエフェクトMODとの接続は作っていません。

## 確認のやり直し方

試験用のコマンド `/mtest` と手順ファイルは開発環境でだけ動き、配布するjarには入りません。

```
python tools/game_check/effects.py                     # 試験用のエフェクトを書き出す
./gradlew runClient -Pworld=flat -PgameCheck=tools/game_check/scripts/show.txt
./gradlew runServer                                    # 別の端末で。ポート25599
python tools/game_check/slow_link.py                   # 25600番で受け、遅らせて25599番へ渡す
./gradlew runClient -Pjoin=localhost:25599 -PgameCheck=tools/game_check/scripts/server-vfx.txt
```
