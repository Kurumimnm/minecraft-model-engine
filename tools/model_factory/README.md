# model_factory

GLB / glTF / OBJ / .blend の原型を、編集できるキューブモデルに変換するオフラインツールです。
Blender、Blockbench、MCP、ネット接続、ゲーム本体は不要です（`.blend` を読むときだけBlenderか `bpy` を使います）。

```
pip install -e tools/model_factory            # Python 3.11以上
python -m model_factory inspect input.glb --write-config asset.yaml
python -m model_factory convert input.glb --config asset.yaml --out build/asset
python -m model_factory preview build/asset --views front,left,right,back,top,bottom,perspective
python -m model_factory validate build/asset
python -m model_factory export build/asset --format bbmodel
```

## 作業の流れ

1. `inspect` が部位、骨、材質、連結成分を一覧にし、編集できる設定ファイルを書き出します。
2. 設定ファイルで部位の分け方と細かさを決めて `convert` します。
3. `preview/*_compare.png` を見ます。左が原型、中央が結果、右が差分（赤は欠け、青ははみ出し）です。
4. 気になる部位の設定だけを変えて変換し直すか、`export` してBlockbenchで仕上げます。

数値の基準を満たさない場合は終了コード10を返し、`manifest.json` の `reasons` に理由を書きます。
基準を満たしても、見た目の合否は人が判断します。

## 出力

| ファイル | 内容 |
|---|---|
| `model.json` | 正式なモデルデータ（[スキーマ](../../schemas/model_engine/v1/model.schema.json)） |
| `textures/base.png`, `emissive.png` | テクスチャアトラス、発光部分 |
| `animations/<名前>.json` | アニメーション（[スキーマ](../../schemas/model_engine/v1/animation.schema.json)） |
| `editable/config.yaml` | 自動調整後の設定。複製して編集し、再変換に使えます |
| `preview/` | 方向ごとの原型、結果、比較画像 |
| `manifest.json` | 入力のハッシュ、設定、計測値、試した調整の履歴、警告 |

原型は出力先に入れません。出力先に関係のないファイルがある場合は、`--force` を付けても書き込みません。

## 設定

```yaml
schemaVersion: 1
id: example:test_asset
mode: detailed_cuboid        # rigid_cuboid（既定） | detailed_cuboid | hybrid | manual
seed: 0
input: {up: "+y", forward: "+z", scale: 1.0, target_height: null, origin: keep, max_size: 512}
defaults:
  resolution: 0.125          # 残したい細かさ（ブロック）
  strategy: auto             # auto | box | voxel（段々） | oriented（回転直方体）
  cuboid_cost: 0.006         # 小さいほど細かく分割する。品質と描画負荷の調整はここで行う
  max_cuboids: 48
  thickness: 0.0625          # 布など、厚みのない面に与える厚さ
  color_tolerance: 40        # voxelで結合してよい色の差。nullで無効
  symmetry: null             # x にすると、原型が本当に左右対称なときだけ片側を写す
  protect: false             # 細い突起を優先して残す
  angle_snap: null           # 例: 22.5
parts:                       # 上から順に当てはめる。残りはノードごとに自動で部位になる
  - id: banner
    match: {nodes: ["cloth*"]}   # nodes / materials / bones / components / box
    resolution: 0.0625
texture: {density: 16, padding: 1, max_size: 4096, palette: null, palette_size: null,
          bake_lighting: false, cull_hidden_faces: true}
animations:                  # 名前は元データのクリップ名。* が使えます
  include: ["*"]
  loop: []                   # 最初と最後の姿勢が同じクリップは自動でループになります
  once: []
  events: []                 # 例: {clip: move, time: 0.25, name: step}
  trim_start: true           # 最初のキーより前の空き時間を除く
  position_tolerance: 0.001
  rotation_tolerance: 0.1
sockets: ["socket_*", "socket.*"]
motion: {gap: 0.03125, penetration: 0.15, turn_speed: 1080, stretch: 1.6}   # 動作検査の許容値
lods: []                     # 遠景用の粗い版。例: [{pixels: 160, detail: 2}, {pixels: 60, detail: 4}]
                             # 画面上の高さがpixels未満なら、detail倍の粗さで作った版を表示。最大4つ、manualでは不可
quality: {min_view_iou: 0.90, min_part_iou: 0.75, max_surface_error: 1.0, refine_steps: 3, image_size: 512}
```

- `rigid_cuboid` は全部位で同じ解像度を使います。`detailed_cuboid` は部位別の解像度と `oriented` を使えます。
- 直方体は、部位と骨の境界を越えて結合しません。
- `hybrid` は `detailed_cuboid` に加えて、`mesh: true` を付けた部位だけをメッシュのまま残します（`max_triangles`、`smooth` も部位ごとに指定できます）。
- `manual` は既存の `.bbmodel` を形を変えずに読み込み、検証と変換だけを行います。

- 動作検査だけを行う場合は `python -m model_factory motion <アセット>`、姿勢を画像で見る場合は `preview <アセット> --clip move --time 0.35` を使います。

## 終了コード

0 成功 / 1 その他 / 2 使い方の誤り / 3 入力の不備 / 4 設定の不備 / 5 出力先の拒否 / 6 不正なモデル / 7 未実装 / 10 要確認

## テスト

```
pip install -e "tools/model_factory[test]"
cd tools/model_factory && python -m pytest
```

Blockbench本体での確認方法は [blockbench_check](../blockbench_check/README.md) にあります。

`validate` は `.vfx.json` と `.timeline.json` も検査できます。モデルのフォルダーの代わりにファイルを指定します。
