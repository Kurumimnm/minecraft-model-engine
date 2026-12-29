# minecraft-model-engine

Minecraftのキューブ造形を保ったまま、高品質なモデル、アニメーション、演出を作るための汎用基盤です。
対象は Minecraft 26.3 / NeoForge 26.3 です。特定のモブ、武器、攻撃は含みません。

| 領域 | 状態 |
|---|---|
| Asset Factory（`tools/model_factory`） | 段階1を実装済み。使い方は [README](tools/model_factory/README.md) |
| Hybrid Model Runtime（MOD内の描画とアニメーション） | 未着手（段階2と3） |
| Combat VFX Runtime | 未着手（段階6） |

- 仕様書: [docs/SPEC.md](docs/SPEC.md)
- 段階0の調査と計画: [docs/stage-0-survey.md](docs/stage-0-survey.md)
- 段階1の結果: [docs/stage-1-report.md](docs/stage-1-report.md)
