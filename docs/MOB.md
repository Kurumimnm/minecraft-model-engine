# モデルを生きたMOBにする

できあがったモデルを、歩き回り、戦い、倒れるMOBにします。体力や速さは、モデルの大きさ、骨、動きから自動で決まり、あとから変えられます。

```
python -m model_factory pipeline design.yaml --out work --mob auto
python -m model_factory mob make work/model/asset mob.yaml --out work/model     # 完成したモデルだけに付ける
```

Model Studioでは「MOB」のタブで変えられます。変更にClaudeの利用枠は使いません。`--auto` と一緒に使うと、`--mob "縄張りに入った人を追い回す"` のような文章から、Claudeが `mob.yaml` を書きます。

## mob.yaml

書いた項目だけが自動の値に代わります。全部省いてもかまいません。

```yaml
schemaVersion: 1
name: 殻の獣              # ゲームでの名前
kind: hostile             # hostile=見つけると襲う、neutral=やり返す、passive=逃げる
health: 40                # 2でハート1個。ゾンビは20
damage: 5                 # ゾンビは3
attacks:
  - {clip: headbutt, parts: [head]}
  - {clip: tail_sweep, from: 0.3, to: 0.6, parts: [tail_02], damage: 1.5, reach: 2}
weak: {head: 2, body: 0.5}
```

| 項目 | 内容 | 省いたとき |
|---|---|---|
| `kind` | 性格 | `neutral` |
| `flying` | 空を飛ぶ | `walk` がなく、`fly` や `float` があれば飛ぶ |
| `health` `damage` `armor` `knockback_resistance` | 強さ | 大きさから（`armor` は0） |
| `walk_speed` `chase_speed` | 1秒に進むブロック数 | 動きの足の運びに合う速さ |
| `sight` `cooldown` `experience` | 気づく距離、攻撃の間隔（20で1秒）、経験値 | 大きさから（間隔は20） |
| `look` | 首と頭を、見ている相手へ向ける | 頭だけの骨があれば使う |
| `feet` | 足を段差や斜面に合わせ、ひざを曲げる | 節のある脚があれば使う |
| `clips` | `idle` `walk` `run` `turn_left` `turn_right` `death` に使う動き | 名前から選ぶ。`death` がなければ横に倒れる |
| `attacks` | 攻撃に使う動き | `bite` や `slam` のような名前の、繰り返さない動き。`[]` ならなし |
| `weak` | 部位ごとの、受けるダメージの倍率 | 全部1 |

攻撃の `from` と `to` は当たる時刻（動きの秒）、`parts` は当たる部位、`reach` は攻撃を始める間合い（互いの体の箱の隙間）、`damage` は攻撃力への倍率です。`clip` だけ書けば、いちばん速く動く瞬間と部位から計算します。攻撃の動きが1つもないMOBは、近づいて触れるだけで攻撃します。

部位の名前は当たり判定（`hitbox.json`）のものです。`head` は `head_2` のような続きも含みます。

## ゲームでの動き

- 当たった部位が相手に触れた瞬間にダメージが入ります。1回の攻撃で、同じ相手に当たるのは1度です。同じ動きに付けたエフェクトと音も、一緒に出ます。
- 当たるのは、狙っている相手とプレイヤーです。
- 首を向けると、頭の当たり判定も一緒に回ります。
- 足を合わせられる段差は、脚の長さの6割までです。丸まる、別の姿になるなどの動きの間は、首も足も動かしません。
- 敵対するMOBは、難易度がピースフルだと消えます。

`play` と「Minecraftを開く」では、後ろの柵の中に生きたMOBが1体います。クリエイティブモードの人は襲われません。

## MODに入れる

`deploy` は、データと一緒に次を置きます。

- `<@Modのあるパッケージ>/mob/<名前>.java`: `ModelMob` を継いだクラス。登録もこの中で済むので、ほかのファイルを直す必要はありません
- スポーンエッグ（モデルの色から描いた絵）と、日本語と英語の名前

クラスは自分のものとして書き換えてかまいません。書き換えたあとの `deploy` は、そのファイルを残します。クラスが要らないときは `--no-java` を付けます。ゲームでは `/summon mymod:statue` かスポーンエッグで出します。

```java
public class Statue extends ModelMob {
    // 自分の行動を足す
    @Override protected void behave(MobDefinition d, double hurry) {
        super.behave(d, hurry);
        goalSelector.addGoal(3, new LeapAtTargetGoal(this, 0.4f));
    }

    // 当てたときに毒を足す
    @Override protected boolean hit(ServerLevel level, Entity e, MobDefinition.Attack attack) {
        boolean hurt = super.hit(level, e, attack);
        if (hurt && e instanceof LivingEntity l) l.addEffect(new MobEffectInstance(MobEffects.POISON, 100));
        return hurt;
    }
}
```

強さや攻撃は `data/<MOD ID>/model_engine/<モデル名>/mob.json` にあり、`/reload` で変わります。`assets` にも同じ内容を置きます（首と足、歩き方に使います）。

自分で作ったMOBでも、`LivingEntity` を `ModelEntityRenderer` で描き、`mob.json` があれば、首の向きと足の接地は自動で付きます。

## できないこと

- 自然には湧きません。湧く場所と数は、MODのバイオームの設定で決めてください。
- 落とし物は、MODのルートテーブルで決めてください。
- 遠距離攻撃、乗る、懐く、繁殖、段階のあるボス戦は作りません。クラスに書き足してください。
- 攻撃の動きで、体そのものが前へ進むことはありません。見た目の踏み込みだけです。
- 首を向けられるのは、頭が1つのモデルだけです。
