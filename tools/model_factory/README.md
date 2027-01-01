# model_factory

GLB / glTF / OBJ / .blend の原型を、編集できるキューブモデルに変換するオフラインツールです。画像や文章から書いた設計データをもとに、原型そのものを作ることもできます。
変換にBlender、Blockbench、MCP、ネット接続、ゲーム本体は不要です。`generate` と `.blend` の読み込みだけは、Blenderか `bpy` を使います。

```
pip install -e tools/model_factory            # Python 3.11以上
python -m model_factory make input.glb --quality high --height 3     # 下の作業を一度に行い、input_cuboid/ に出力
python -m model_factory design brief --out work --id mymod:statue --image front=statue.png   # 設計データを書くための資料を集める
python -m model_factory generate work/design.yaml                    # 設計データ → Blenderで造形 → Model Engineの出力
python -m model_factory improve work/design.yaml                     # 元の絵に近づくように設計データを整え、残った違いを一覧にする
python -m model_factory make statue.glb --rig auto                   # 骨のないモデルに骨を付けて変換（docs/RIG.md）
python -m model_factory rig suggest statue.glb                       # 骨格の提案だけを作り、手で直す
python -m model_factory make statue.glb --rig auto --motion auto     # 待機、歩行などの動きも付ける（docs/MOTION.md）
python -m model_factory pipeline statue.glb --out work --height 2     # お手本にして作り直し、MODへの配置まで（docs/PIPELINE.md）
python -m model_factory effect suggest asset --text "着地で衝撃波" --out effects.yaml     # エフェクト（docs/EFFECTS.md）
python -m model_factory animate film build/asset --out film          # 動きをGIFと動画で見る
python -m model_factory doctor                                       # メモリ、CPU、Blenderの検出結果
python -m model_factory inspect input.glb --write-config asset.yaml
python -m model_factory convert input.glb --config asset.yaml --out build/asset
python -m model_factory preview build/asset --views front,left,right,back,top,bottom,perspective
python -m model_factory validate build/asset
python -m model_factory export build/asset --format bbmodel
python -m model_factory apply build/asset edited.bbmodel --out build/asset_edited     # Blockbenchでの変更を取り込む
python -m model_factory evaluate build/asset_edited input.glb --config asset.yaml     # 原型と比べ直す
```

## 画面で作る

`python -m model_factory studio` で、素材を入れるだけで完成まで進む画面が開きます。[STUDIO.md](../../docs/STUDIO.md)

## 画像や文章から作る

設計データの書き方は [docs/DESIGN.md](../../docs/DESIGN.md) にあります。造形には次のどちらかが必要です。

- Blender本体: 自動で探します。見つからないときは環境変数 `MODEL_FACTORY_BLENDER` に実行ファイルの場所を書きます。
- Pythonの部品: `pip install bpy`。Blender本体の代わりになります。bpy 5.3.1はPython 3.13専用です（ほかの版は [PyPI](https://pypi.org/project/bpy/) で確認。動作を確かめたのはLinuxだけです）。

`doctor` の `can_generate` が `true` なら使えます。出力は設計データの隣の `generated/` です。

| ファイル | 内容 |
|---|---|
| `model.blend`, `model.glb` | Blenderで編集できる原型（動きはAction）と、変換の入力 |
| `asset/`, `pack/`, `<名前>.bbmodel` | Model Engineのアセット、リソースパック、Blockbench用 |
| `preview/` | 全方向の一覧、1回転のGIF、元の絵との比較、品質の比較 |
| `config.yaml`, `build/` | 変換設定と、Blenderへ渡した組み立てデータ |
| `report.json` | 計測値、推定した内容の一覧、手直しの取り込みと競合 |

`improve` は `improved/` に、改善前（`before/`）、改善後（`after/`）、比較画像（`before_after.png`）、変更の一覧と残った違い（`report.json`）を書きます。回数は `--rounds`、時間は `--minutes` で制限します。

画像の解析は既定でClaude Codeとの会話（`--analyzer session`）が担当し、追加料金は必要ありません。ほかのプログラムを使う場合は `--analyzer command --command "..."` を指定します。プログラムは `brief.json` の場所を最後の引数で受け取り、設計データを標準出力に書きます。

## 作業の流れ

1. `inspect` が部位、骨、材質、連結成分を一覧にし、編集できる設定ファイルを書き出します。角、爪、飾りなどの細い部分は自動で別の部位になり、部位ごとに細かさ、テクスチャの密度、左右対称が選ばれます。`--picture parts.png` で部位の名前入りの絵、`--height 3` で高さ（ブロック）を指定できます。部位をノードごとに分けるだけの従来の動作は `--split nodes` です。
2. 設定ファイルで部位の分け方と細かさを決めて `convert` します。
3. `preview/*_compare.png` を見ます。左が原型、中央が結果、右が差分（赤は欠け、青ははみ出し）です。
4. `preview/quality.png` で、動いている姿勢と細部の拡大も原型と見比べます。
5. 気になる部位の設定だけを変えて変換し直すか、`export` してBlockbenchで仕上げ、`apply` で戻します。

数値の基準を満たさない場合は終了コード10を返し、`manifest.json` の `reasons` に理由を書きます。
基準を満たしても、見た目の合否は人が判断します。

## 品質の段階とPCの性能

`make` と `inspect --write-config` の `--quality` で選びます。`high` は細かさを2倍にし、直方体の上限とテクスチャの密度も合わせて上げます。

| 段階 | 直方体の数 | 最も悪い方向の輪郭一致率 | 最大メモリ | 向いているもの |
|---|---|---|---|---|
| `standard` | 497〜1,499 | 0.91〜0.93 | 1 GB未満 | 数多く出すモデル、ブロックらしい大きな面を残したいもの |
| `high` | 1,945〜5,614 | 0.95〜0.96 | 約1〜2.3 GB | 近くで見る、数の少ないモデル |

数値は検証用の3モデル（[段階8の報告](../../docs/stage-8-report.md)）の計測です。4倍の細かさも試しましたが、直方体が3倍に増えて一致率は変わらなかったため、段階に入れていません。

- 品質は人が選びます。PCの性能で自動的に変わることはなく、メモリが少なくても黙って品質を下げません。
- メモリとCPUは速さに効きます。使うプロセス数は空きメモリから決まり、`--jobs` で変えられます。数を変えても結果は同じです。
- 補助プロセスがメモリ不足で止まったら、数を減らして続きから計算します。1つでも足りないときは、理由を出して終了します。
- 変換はCPUだけを使います。GPUの性能は、変換の速さにも品質にも影響しません。
- CPUの種類が違うPC（WindowsとApple Siliconなど）では、小数の丸めの違いで直方体の数が少し変わることがあります。

## 出力

| ファイル | 内容 |
|---|---|
| `model.json` | 正式なモデルデータ（[スキーマ](../../schemas/model_engine/v1/model.schema.json)） |
| `textures/base.png`, `emissive.png` | テクスチャアトラス、発光部分 |
| `animations/<名前>.json` | アニメーション（[スキーマ](../../schemas/model_engine/v1/animation.schema.json)） |
| `editable/config.yaml` | 自動調整後の設定。複製して編集し、再変換に使えます |
| `preview/` | 方向ごとの原型、結果、比較画像 |
| `preview/quality.png`, `quality.json` | 10方向、細部、色、関節、動作中の比較（下の「品質の評価」） |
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
  strategy: auto             # auto | box | voxel（段々） | oriented（回転直方体） | exact（原型がすでに直方体なら形もテクスチャもそのまま）
  cuboid_cost: 0.006         # 小さいほど細かく分割する。品質と描画負荷の調整はここで行う
  max_cuboids: 48
  thickness: 0.0625          # 布など、厚みのない面に与える厚さ
  color_tolerance: 40        # voxelで結合してよい色の差。nullで無効
  symmetry: null             # x にすると、原型が本当に左右対称なときだけ片側を写す
  protect: false             # 細い突起を優先して残す
  angle_snap: null           # 例: 22.5
  density: null              # この部位だけのテクスチャ密度
  mirror: null               # 反対側の部位のID。その形を左右反転して使う
parts:                       # 上から順に当てはめる。残りはノードごとに自動で部位になる
  - id: banner
    match: {nodes: ["cloth*"]}   # nodes / materials / bones / components / box / detail
    resolution: 0.0625
texture: {density: 16, padding: 1, max_size: 4096, palette: null, palette_size: null,
          bake_lighting: false, cull_hidden_faces: true, sampling: point}   # dominant: 1マスの中で最も代表的な色を使う
animations:                  # 名前は元データのクリップ名。* が使えます
  include: ["*"]
  loop: []                   # 最初と最後の姿勢が同じクリップは自動でループになります
  once: []
  events: []                 # 例: {clip: move, time: 0.25, name: step}
  trim_start: true           # 最初のキーより前の空き時間を除く
  position_tolerance: 0.001
  rotation_tolerance: 0.1
auto: {split: false, detail: 1.0, max_density: 2}   # split: どの部位にも当てはまらない面を骨と細部で自動分割
joints: {fill: false, regroup: false}               # fill: 関節の中に隠れた直方体を入れ、曲げたときの隙間を防ぐ
                                                    # regroup: 動きで体から離れる布の切れ端などを、周りと同じ骨に付け替える
manual: {asset: null, parts: changed, clips: changed}   # 手で直したアセット。直した部位と動きをそのまま使う
sockets: ["socket_*", "socket.*"]
motion: {gap: 0.03125, penetration: 0.15, turn_speed: 1080, stretch: 1.6}   # 動作検査の許容値
lods: []                     # 遠景用の粗い版。例: [{pixels: 160, detail: 2}, {pixels: 60, detail: 4}]
                             # 画面上の高さがpixels未満なら、detail倍の粗さで作った版を表示。最大4つ、manualでは不可
quality: {min_view_iou: 0.90, min_part_iou: 0.75, max_surface_error: 1.0, refine_steps: 3, fineness: 1.0, image_size: 512, evaluate: true}
                             # fineness: 基準の何倍細かい設定か。--quality high は2にし、増えた直方体を評価で不利にしない
```

- `rigid_cuboid` は全部位で同じ解像度を使います。`detailed_cuboid` は部位別の解像度と `oriented` を使えます。
- 直方体は、部位と骨の境界を越えて結合しません。
- `hybrid` は `detailed_cuboid` に加えて、`mesh: true` を付けた部位だけをメッシュのまま残します（`max_triangles`、`smooth` も部位ごとに指定できます）。
- `manual` は既存の `.bbmodel` を形を変えずに読み込み、検証と変換だけを行います。動きも読み込みます。
- `inspect --write-config` が書く設定では、`sampling: dominant`、`fill`、`regroup` が有効です。設定に書かなければ従来どおり無効です。

- 動作検査だけを行う場合は `python -m model_factory motion <アセット>`、姿勢を画像で見る場合は `preview <アセット> --clip move --time 0.35` を使います。

## 品質の評価

`convert` と `evaluate` は、輪郭の一致率に加えて次を調べ、問題があれば `reasons` に部位と時刻を書きます。

| 項目 | 内容 |
|---|---|
| `views` | 10方向の輪郭、奥行き、内側の線（鎧の継ぎ目、眉、口など）、模様 |
| `details` | 角、爪、飾りなどを1つずつ調べ、欠損（lost）、弱い（weak）、残っている（ok）に分ける。先端まで届いているかも見る |
| `colours` | 原型の主な色が結果に残っているか |
| `joints` | 形がなくなった骨、離れた関節 |
| `motion` | 原型を同じ姿勢に曲げて比べる。輪郭の悪化、開いた穴、体から離れて浮いた直方体 |

目安の数値であり、見た目の良し悪しは決めません。

## Blockbenchとの往復

- `export` は形、骨、テクスチャ、発光、Socket、すべての動きとイベントを書き出します。曲がるメッシュは硬いメッシュとして表示されます。
- `apply` は元のアセットと比べて、変えた部分だけを取り込みます。触っていない部分は1桁も変わりません。部位名、材質、骨の拡大率、メッシュの曲がり方など、Blockbenchが保存しない情報も元から引き継ぎます。元のアセットは書き換えません。変更の一覧は `manifest.json` の `edits` にあります。
- 原型を直して変換し直すときは、設定に `manual: {asset: build/asset_edited}` を書きます。手で直した部位と動きは残り、ほかの部位だけが新しくなります。
- 読み込めるもの: 直方体（回転、反転、`inflate`、箱UV、回転や繰り返しのUV、面ごとに別のテクスチャ）、メッシュ、Locator、キーフレーム（直線、段階、Catmull-Rom、ベジェ、前後で値の違うキー）、形式4.0〜5.0。
- 読み込めないもの: 数式（Molang）を使う動き、IK、global rotation。その動きだけを外して警告します。先にBlockbenchでキーフレームに焼き込んでください。

## 終了コード

0 成功 / 1 その他 / 2 使い方の誤り / 3 入力の不備 / 4 設定の不備 / 5 出力先の拒否 / 6 不正なモデル / 7 未実装 / 10 要確認

## テスト

```
pip install -e "tools/model_factory[test]"
cd tools/model_factory && python -m pytest
```

Blockbench本体での確認方法は [blockbench_check](../blockbench_check/README.md) にあります。

`validate` は `.vfx.json` と `.timeline.json` も検査できます。モデルのフォルダーの代わりにファイルを指定します。
