# minecraft-model-engine

Minecraftのキューブ造形を保ったまま、高品質なモデル、アニメーション、演出を作るための汎用基盤です。
対象は Minecraft 26.3 / NeoForge 26.3 です。特定のモブ、武器、攻撃は含みません。

| 領域 | 状態 |
|---|---|
| 画像、文章からの造形（`design`、`generate`） | 設計データ（段階9）、Blenderによる自動造形（段階10）、テクスチャ制作（段階11）、自動改善（段階15、`improve`）を実装済み。書き方は [docs/DESIGN.md](docs/DESIGN.md)、例は [examples/designs](examples/designs) |
| 骨格（`rig`、`make --rig`） | 骨のないモデルへの自動リギング（段階12）を実装済み。手順は [docs/RIG.md](docs/RIG.md) |
| 動き（`animate`、`make --motion`） | 骨格に合わせた待機、歩行、走行、飛行などの自動制作（段階13）を実装済み。手順は [docs/MOTION.md](docs/MOTION.md) |
| エフェクト（`effect`） | 文章や設定からの炎、煙、光線、衝撃波、残像などの制作（段階14）を実装済み。手順は [docs/EFFECTS.md](docs/EFFECTS.md) |
| まとめて実行（`pipeline`、`deploy`） | 画像、文章、3Dモデルから、MODへの配置までを1つのコマンドで行う仕組み（段階17）を実装済み。手順は [docs/PIPELINE.md](docs/PIPELINE.md) |
| 音（`sound`） | 設定からの鳴き声、足音、攻撃音などの合成と、動きに合わせた再生。手順は [docs/SOUNDS.md](docs/SOUNDS.md) |
| MOB（`mob`） | 体力、速さ、攻撃、首の向き、足の接地を付けた生きたMOBと、MOD用のクラスとスポーンエッグ。手順は [docs/MOB.md](docs/MOB.md) |
| 当たり判定（`hitbox.json`） | 形と動きから部位ごとの判定を自動で作り、ゲーム内で動きに付いていく。使い方は [docs/GUIDE.md](docs/GUIDE.md) の4章 |
| 画面での自動制作（`studio`） | 素材を入れると、Claude Codeの呼び出しを含めて完成まで自動で進む画面を実装済み。作る前に題材と動きを考えてまとめ、変形を含む動きまで設計する。手順は [docs/STUDIO.md](docs/STUDIO.md) |
| Asset Factory（`tools/model_factory`） | 段階1と、実用モデル向けの改善（段階8）を実装済み。使い方は [README](tools/model_factory/README.md) |
| Hybrid Model Runtime | 描画（段階2）、アニメーション（段階3）、統合確認（段階4）、部分メッシュ（段階5）、LODとモデルビューア（段階7、`/modelviewer`）を実装済み |
| Combat VFX Runtime | エフェクトと時間軸（段階6）を実装済み |

- **画面だけで作る: [docs/STUDIO.md](docs/STUDIO.md)**（`studio.command` か `studio.bat` をダブルクリック）
- コマンドで1体作る: [docs/PIPELINE.md](docs/PIPELINE.md)
- **使い方: [docs/GUIDE.md](docs/GUIDE.md)**（見本MOD: [examples/mymod](examples/mymod)）
- 仕様書: [docs/SPEC.md](docs/SPEC.md)
- 段階0の調査と計画: [docs/stage-0-survey.md](docs/stage-0-survey.md)
- 段階1の結果: [docs/stage-1-report.md](docs/stage-1-report.md)
- 段階2の結果: [docs/stage-2-report.md](docs/stage-2-report.md)
- 段階3と4の結果: [docs/stage-3-4-report.md](docs/stage-3-4-report.md)
- 段階5の結果: [docs/stage-5-report.md](docs/stage-5-report.md)
- 段階6の結果: [docs/stage-6-report.md](docs/stage-6-report.md)
- 段階7の結果とビューアの使い方: [docs/stage-7-report.md](docs/stage-7-report.md)
- 段階8の結果（実用モデルの変換、編集、検証）: [docs/stage-8-report.md](docs/stage-8-report.md)
- 段階9と10の結果（画像、文章からの造形）: [docs/stage-9-10-report.md](docs/stage-9-10-report.md)
- 段階11と15の結果（テクスチャ、自動改善）: [docs/stage-11-15-report.md](docs/stage-11-15-report.md)
- 段階12の結果（自動リギング）: [docs/stage-12-report.md](docs/stage-12-report.md)
- 段階13の結果（アニメーション制作）: [docs/stage-13-report.md](docs/stage-13-report.md)
- 段階14の結果（エフェクト制作）: [docs/stage-14-report.md](docs/stage-14-report.md)
- 段階16の結果（Blockbenchでの実機検証）: [docs/stage-16-report.md](docs/stage-16-report.md)
- 3Dモデルを自然なMinecraftモデルに作り直す方式: [docs/remake-report.md](docs/remake-report.md)
- 段階17の結果（統合コマンド、MODへの配置、全体の確認）: [docs/stage-17-report.md](docs/stage-17-report.md)
