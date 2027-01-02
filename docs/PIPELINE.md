# 1つのコマンドで、MODまで

画像、文章、3Dモデルのどれかを渡すと、造形、骨、動き、エフェクトを付けて、自分のMODに入れる準備まで進めます。

```
python -m model_factory pipeline statue.glb --out work --height 2 --effects "着地で衝撃波と土煙" --project ../mymod
```

止まったところで `work` に状態が残ります。**続きは `--out` だけで再開できます。**

```
python -m model_factory pipeline --out work            # 続きから。終わった段階はやり直さない
python -m model_factory pipeline --out work --write    # MODへのコピーまで行う
```

**設計までClaude Codeに任せるには `--auto` を付けます。** 画面で同じことをするなら [STUDIO.md](STUDIO.md) を見てください。

## 入力ごとの流れ

| 入力 | 流れ |
|---|---|
| 3Dモデル（`.glb` など） | お手本の資料作り → **設計** → 確認 → 骨 → 造形 → 動き → エフェクト → 検査 → 配置 |
| 3Dモデル、`--style trace` | 元の表面をなぞって変換（骨と動きも付ける）→ エフェクト → 検査 → 配置 |
| 画像（`front=a.png side...` のように向きを付けて複数可）、文章（`--text`） | 資料作り → **設計** → 確認 → （改善）→ 骨 → 造形 → エフェクト → 検査 → 配置 |
| `design.yaml` | 確認から |

### 3Dモデルの2つの方式

| `--style` | 結果 | 向いているもの |
|---|---|---|
| `remake`（既定） | 元のモデルは**お手本**。体、頭、角、翼、尾を読み取り、少ない直方体で設計し直す。関節は重なり、曲げても途切れない | 生き物、キャラクター、動かすもの全般。AIで作ったモデル |
| `trace` | 元の表面を、多くの小さな直方体でなぞる。設計は要らない | 動かさない置物、形を正確に残したいもの |

前の版で作り始めたフォルダーは、`trace` のまま続きます。方式を変えるときは、別の `--out` を使ってください。

画像、文章、`remake` の3Dモデルでは、「設計」で一度止まります。`work/brief/brief.json` と画像を見て `design.yaml` を書くのは、Claude Code（または人）の仕事です。Claude Codeに「`work/brief` の設計を書いて、pipelineを続けて」と頼めば、そのまま最後まで進みます。別料金のAPIは使いません。自分のPCの画像解析プログラムを使うなら `--analyzer command --command "..."` を指定すると、止まらずに進みます。このコマンドは保存しません。受け取ったフォルダーから知らないプログラムが動くのを防ぐため、画像解析をやり直すときは毎回指定してください。

## よく使う指定

| 指定 | 意味 |
|---|---|
| `--quality high` | 曲面を細かく作る。時間がかかる |
| `--height` | 3Dモデルはブロック、画像からの設計は画素（16で1ブロック） |
| `--rig` `--motion` | `auto`（既定）、ひな形やファイルの名前、`none` |
| `--effects` | 文章か `effects.yaml` |
| `--sounds` | `sounds.yaml`（[SOUNDS.md](SOUNDS.md)）。`--auto` と一緒なら文章か `auto` |
| `--mob` | `auto` か `mob.yaml`（[MOB.md](MOB.md)）。`--auto` と一緒なら文章も |
| `--improve` | 絵に近づける自動改善も行う |
| `--until generate` | その段階で止める |
| `--redo effect` | その段階から後をやり直す |

どの段階も、`design`、`rig`、`generate`、`make`、`animate`、`effect`、`sound`、`mob`、`deploy` として別々にも実行できます。

## やり直しと手直し

- 材料（設計、設定、動きやエフェクトのファイル、画像）が変わった段階と、その後だけが動きます。
- 途中で失敗しても、終わった段階は残ります。原因を直して同じコマンドを実行してください。
- `model/*.bbmodel` をBlockbenchで直して保存すると、次の実行で取り込みます。直した部位と動きは、その後も残ります。
- 終了コードは、0が完了、10が「確認か作業が必要」、それ以外が誤りです。詳しい内容は `work/pipeline.json` にあります。

## 最終確認（play）

```
python -m model_factory play work
```

Minecraftを開き、平らなワールドに、動きごとにモデルを並べます。そのまま歩き回って見られます。コマンドは、ゲームが開いた時点で終わり、ゲームは開いたまま残ります（初回は数分かかります。Java 25が必要です）。ゲームを開かずに見るなら、`work/model/preview/` の `turn.gif`、`sheet.png`、`motions/motions.mp4` です。

並んだモデルは、剣でたたいたり矢を当てたりできます。当たると赤くなり、当たった部位の名前とダメージが画面の下に出ます。F3+B（Macは fn+F3+B）を押すと、部位ごとの当たり判定が緑の線で見えます。当たり判定がなかった頃に作ったモデルにも、開くときに付けます。

## MODの開発中にClaude Codeへ頼むとき

Claude Codeは、次の順に進めてください。

1. `pipeline` を実行し、設計で止まったら `brief.json` と絵、[DESIGN.md](DESIGN.md) を読む。まず `concept.md` に、何を作るか、らしさ、どう動くか、動くと輪郭がどう変わるか、変形に要る部品をまとめ、それを形にする `design.yaml` を書く。その題材らしい動きは `motion.yaml` に書き（[MOTION.md](MOTION.md)）、`design.yaml` に `motion: motion.yaml` を足して続ける。細かい判断は依頼者に聞かず、自分で決めて `concept.md` に残す。
2. できあがったら `model/preview/` の `sheet.png`、`quality.png`、`reference_*.png`、`motions/motions.png` を見て、元の絵と比べる。おかしい所は `design.yaml` を直し、`pipeline` を続ける。
3. `play` でMinecraftを開き、依頼者に見てもらう。**見た人が良いと言うまで、MODへ書き込まない。**
4. `deploy` を `--write` なしで実行して予定を見せ、了解を得てから `--write` を付ける。

## MODに入れる（deploy）

```
python -m model_factory deploy work/model ../mymod                     # 予定を見るだけ。何も書かない
python -m model_factory deploy work/model ../mymod --write             # 実際にコピーする
python -m model_factory deploy work/model ../mymod --name mymod:statue --write
```

- `src/main/resources` の `assets` と `data` に、モデル、テクスチャ、動き、当たり判定、エフェクト、時間軸を入れます。IDは、MODの名前に自動で書き換えます。
- **自分で置いたのではないファイル、置いた後に直されたファイルが1つでもあれば、何も書かずに止まります。** `--force` を付けると置き換えますが、元のファイルはMODのフォルダーの `model_engine_backup/` に残ります。
- 前に置いて不要になったファイルは消します。直されていれば残して知らせます。
- NeoForgeの版が違う、エンジンへの依存が書かれていない、といった問題も知らせます。Javaとビルドの設定は書き換えません。

結果の `use` に、コードに書くIDと、`/modelviewer` のコマンドが出ます。コードの例は [GUIDE.md](GUIDE.md) の4章と5章にあります。
