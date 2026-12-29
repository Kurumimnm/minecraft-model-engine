# 段階0: 調査と計画（2026-12-30）

## 1. 実バージョンと根拠

| 項目 | 値 | 根拠 |
|---|---|---|
| 開発先 | `Kurumimnm/minecraft-model-engine`、調査時点でコミットなし | `git ls-remote` |
| 「26.3」の意味 | Minecraft本体の版 | NeoForgeの `26.3.x` ブランチの `gradle.properties` に `minecraft_version=26.3` |
| Java | 25 | 同ファイルの `java_version=25` |
| 使用候補のNeoForge | 26.3.0.100 | 同じ作者のKurumimnmodの `gradle.properties` |
| ビルド | ModDevGradle 2.0.148、Gradle 9.2.1 | Kurumimnmodの `build.gradle` とREADME |

Kurumimnmodは構成例として読んだだけで、変更していません。

## 2. 既存のレンダラー

開発先は空なので、守るべき既存レンダラーはありません。
Kurumimnmod（`feature/boss`）はGeckoLib 5.5.7の `GeoEntityRenderer` でエンティティを、
`SubmitCustomGeometryEvent` で範囲表示を描いています。
本エンジンは別のMOD IDとパッケージにし、GeckoLibに依存せず共存させます。

## 3. 描画APIの候補

次はNeoForge `26.3.x` のソースか、Kurumimnmodの使用箇所で存在を確認しました。

- `SubmitCustomGeometryEvent`: `getSubmitNodeCollector()`、`getPoseStack()`、`getLevelRenderState()`
- `SubmitNodeCollector.submitCustomGeometry(poseStack, renderType, (pose, consumer) -> ...)`
- `EntityRenderersEvent.RegisterRenderers`、`AddClientReloadListenersEvent`
- `PoseStack.rotate(...)`（26.3で `mulPose` から改名）、`RenderTypes`、`LightCoordsUtil`

[26.3 Primer](https://docs.neoforged.net/primer/docs/26.3/) によると、26.3で半透明の順序非依存描画（OIT）が加わり、
`EntityRenderer` のカリング用メソッドに部分tickの引数が加わりました。
`EntityRenderer` と `RenderTypes` は、26.3のソースで確認してから段階2を実装しました。

## 4. 依存の選定

| 用途 | 採用 | ライセンス | 理由 |
|---|---|---|---|
| 変換 | NumPy、SciPy、Pillow、PyYAML、jsonschema | BSD / MIT系 | すべて無料でローカル動作 |
| `.blend` の読み込み | BlenderまたはPyPIの `bpy`（任意） | GPL | 別プロセスで呼び、同梱しない |
| glTFの読み込み | 自作 | - | 骨、重み、材質、破損検査を一か所で扱うため |
| 比較画像 | 自作のソフトウェア描画 | - | GPUなしで毎回同じ画像になるため |
| 確認 | Blockbench 5.2.4（同梱しない） | GPL-3.0 | 書き出し結果の照合 |
| MOD内の数学 | JOML | MIT | Minecraftに同梱 |

Trimesh、Open3D、jgltfは現時点で不要なため採用しません。

## 5. 計画

| 段階 | 内容 | 必要なもの |
|---|---|---|
| 1 | 変換器（[結果](stage-1-report.md)） | 完了 |
| 0残り（完了） | 空のMODのビルドとサーバー起動をベースラインとして記録 | Minecraft配布元への接続 |
| 2 | `model.json` の読み込み、登録、再読み込み、描画、テスト用の描画オブジェクト | 同上 |
| 3 | 骨格、補間、クロスフェード、Socket、glTFアニメーションの変換 | 同上 |
| 4から7 | 仕様書の表のとおり | 同上 |

## 6. 未確定事項

- ベースラインは確認済みです。空のMODの `./gradlew build`、専用サーバーの起動、クライアントでの平坦ワールドへの参加が成功しました。クライアントは仮想ディスプレイ上のソフトウェア描画（Vulkan）です。
- MOD ID、パッケージ名、このリポジトリのライセンスは未決定です。
- 評価の基準値は暫定です。実際の原型で試してから決めます。

## 7. テスト手順

段階1は `cd tools/model_factory && python -m pytest`。段階2以降は `gradlew build`、`runServer`、仮想ディスプレイ上の `runClient` を使う予定です。
