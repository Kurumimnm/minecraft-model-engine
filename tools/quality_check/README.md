# quality_check

実際に人が作った複雑なモデルで、変換の品質を確かめるための手順です。

```
pip install -e tools/model_factory bpy
npm pack pengcut-models-1 pengcut-models-3 pengcut-models-8        # 試験用モデル。展開は空のフォルダーで
python -m model_factory inspect knight.glb --height 3 --write-config knight.yaml --picture parts.png
python -m model_factory convert knight.glb --config knight.yaml --out build/knight
python tools/quality_check/fuse.py knight.glb fused.glb            # AI生成モデルに似せた一体型メッシュを作る
python tools/game_check/game_check.py models run/practical knight=build/knight
./gradlew runClient -PgameCheck=run/practical/steps.txt
python tools/game_check/game_check.py compare run/practical run/screenshots
```

段階8で使ったモデルは Polyfork の `broad-knight-base`、`crystal-dragon-base`、`purple-flame-dragon-base`、`spectral-stag` です（CC BY 4.0、npmの `pengcut-models-1/3/8` に収録）。このリポジトリには入れていません。
`fuse.py` の出力は構造をまねたもので、Tripo AIの実際の出力ではありません。
