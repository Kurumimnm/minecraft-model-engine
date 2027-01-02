# 段階9と10の結果: 画像、文章からの造形

確認日: 2027-01-01。Minecraft 26.3、NeoForge 26.3.0.100、Java 25、Python 3.13、bpy 5.3.1（Linux）。

最初のマイルストーン「画像または文章をもとにClaudeが設計データを作り、Blenderによる造形から既存Model Engineへの出力まで」を、画像から1件、文章から1件、最後まで動かしました。

| 画像から（左が元の絵、中央がモデル、右が輪郭の差） | 文章から |
|---|---|
| ![画像から](images/stage9-10-from-image.png) | ![文章から](images/stage9-10-from-text.png) |

![1回転](images/stage9-10-turn.gif)
![ゲーム内](images/stage9-10-in-game.png)

元の絵は検証用に自作した抽象的な置物です。文章と設計データは [examples/designs](../examples/designs) にあります。

この報告の数値と画像は段階9と10を終えた時点のものです。その後の質感と形の改善は [段階11と15の報告](stage-11-15-report.md) にあります。

## 変更内容

| 追加 | 内容 |
|---|---|
| `schemas/model_engine/v1/design.schema.json`, `design.py` | 設計データの形式と検査。確認できた内容と推定を分ける |
| `analyze.py`, `reference.py` | 画像の計測、目盛り、担当するAIの差し替え口、元の絵とモデルの比較 |
| `primitives.py`, `paint.py` | 10種類の直方体の造形部品と3種類のメッシュ、材質ごとのドット絵 |
| `blender_stage.py`, `generate.py` | Blenderでの組み立て、`.blend` と `.glb` の保存、既存の変換までの一括実行、手直しの保護 |
| `exact.py` | 変換器の新しい方式 `strategy: exact` |
| コマンド | `design brief`、`design measure`、`design check`、`generate` |

既存ファイルの変更は、`exact` の受け口、Blenderの探し方、Blockbenchでの手直しの記録を次の変換へ引き継ぐ処理、`blockbench_check` の保存機能です。Javaのコードは変えていません。

## 設計判断

- **最初から直方体で作ったものは、変換器で作り直さない。** 既存の変換器はメッシュを直方体で近似します。設計どおりの直方体まで近似し直すと形が変わるため、直方体として読み取れる部位はテクスチャごとそのまま通す `exact` を加えました。
- **Blenderに渡すのはデータだけ。** 設計データを展開した `scene.json` を、リポジトリにある固定のスクリプトが読みます。設計データや画像の中のコードを実行する経路はありません。
- **写っていないものを「確認済み」にできない。** 正面の絵だけで奥行きを確認済みと書く、原文にない言葉を引用する、といった設計はエラーになります。推定は `report.json` に残ります。
- **画像の解析は会話の中で行う。** 有料APIは使いません。別のAIは `--analyzer command` でつなげます。
- **手で直したものを優先する。** Blockbenchでの変更は部位ごとに引き継ぎ、設計側の変更とぶつかったら手直しを残して知らせます。編集した `.blend` は確認なしに置き換えません。

## 実行コマンド

```
pip install -e "tools/model_factory[test]" bpy
python -m model_factory design check examples/designs/crystal_beacon/design.yaml
python -m model_factory generate examples/designs/crystal_beacon/design.yaml
python -m model_factory generate examples/designs/lantern_walker/design.yaml
cd tools/model_factory && python -m pytest -n 4
python tools/game_check/game_check.py models run/check lantern=<asset> crystal=<asset>
./gradlew runClient -PgameCheck=run/check/steps.txt
python tools/game_check/game_check.py compare run/check run/screenshots
```

仮想画面では、NeoForgeの起動前の小窓が開けずに止まりました。`run/config/fml.toml` の `earlyWindowControl` を `false` にすると動きます。通常のPCでは必要ない見込みです（未確認）。

## 検証結果

| 確認 | crystal_beacon（画像） | lantern_walker（文章） |
|---|---|---|
| 直方体 / 骨 | 178 / 8 | 313 / 15 |
| 所要時間（1プロセス） | 約13秒 | 約17秒 |
| 元の絵との輪郭一致率、幅の比 | 0.929、1.003倍 | 元の絵なし |
| 元の絵との色の差（ΔE） | 10.6 | 元の絵なし |
| Blenderの原型と変換後（最も悪い方向） | 1.0000 | 1.0000 |
| 実際のBlockbench 5.2.4（Web版）での頂点の誤差 | 0.00001単位以下、UV誤差0 | 0.00002単位以下、UV誤差0 |
| ゲーム内、8方向の画像照合 | すべて一致（0.9999以上） | すべて一致（0.9998以上） |
| ゲーム内、16体を同時に表示 | 9.1 ms/フレーム | 11.0 ms/フレーム |

- フレーム時間は仮想画面とソフトウェア描画での値で、実際のGPUの速さではありません。
- 絵との輪郭の差は、主に先細りや斜めの線が段になった分と、絵に写らない段の上の角石を足した分です。色の差は、絵の滑らかな陰影をドットの段階に置き換えた分を含みます。
- Pythonのテスト: 254件成功（新規60件）。Javaの `./gradlew build` も成功しました。
- Blockbenchの手直し: Blockbenchの機能で `collar_01` を動かして保存し、`generate` で取り込みました。変わったのはその直方体だけで、あとから設計側で同じ部位を変えても手直しが残り、競合として表示されました。この確認は最後の細部修正の前の版で行い、同じ流れの自動テストは最終版で成功しています。

![Blockbench](images/stage9-10-blockbench.png)

### 途中で見つけて直したもの

- 輪や湾曲した板の節どうしが同じ平面で重なり、ゲーム内でちらつくおそれがありました。隣り合う節の高さを2%だけ変えました。例の設計にあった同じ問題も直し、警告は0件です。
- `socket_` で始まる部位がソケットと間違えられました。設計の検査でエラーにします。
- 互いを親にした部位があると検査が終わりませんでした。エラーとして知らせます。

## 未解決の課題と、確認していないこと

- **Reference MeshとHybridは動きますが、品質は直接造形に届いていません。** 丸い体に曲がった角の試作で、最も悪い方向の一致率は0.916（275個、約50秒）、角は「要確認」でした。Hybridの試作は調整前の設定で0.857でした。方式どうしの自動比較はありません。
- 元の絵は自作の1枚だけです。写実的な絵、斜めからの絵、複数方向の絵では試していません。
- 動きはまだ作りません。`.blend` には骨だけがあり、Actionはありません。骨のないモデルへの自動リギング、IK、VFXの作成補助もありません。
- 品質を測って再生成する自動ループはありません。見た目は人またはClaudeが画像を見て判断します。
- 途中で失敗した工程からの再開はありません。毎回最初から作ります（上の例で約15秒）。
- MODプロジェクトへの配置（`deploy`、dry-run）はまだありません。
- Blenderの画面での編集、Blockbenchのデスクトップ版、Windows、MacのBlender本体での `generate`（CIのPython版bpyでは、Windows、Mac、Linuxのすべてで自動テストに成功）、RTX 5070 Tiでの表示は確認していません。

## 次の段階

優先順位に沿って、テクスチャの仕上げ（段階11）と品質評価の自動改善（段階15）に進みます。丸い形の品質もそこで扱います。
