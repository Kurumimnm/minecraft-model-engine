package com.example.mymod;

import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.combat.TimelineRun;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.hitbox.Hittable;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityDimensions;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.Pose;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;
import net.minecraft.world.phys.Vec3;

public final class Robot extends Entity implements Hittable {
    public static final Identifier MODEL = Identifier.fromNamespaceAndPath("mymod", "robot");
    // クリップ名3つ、切り替え秒数、moveクリップの速さ（ブロック/秒）、移動とみなす速さ、旋回とみなす速さ（度/秒）
    public static final Locomotion STEPS = new Locomotion("idle", "move", "turn", 0.25f, 2.5f, 0.3f, 20);
    private static final Identifier SHOW = Identifier.fromNamespaceAndPath("mymod", "show");

    public Robot(EntityType<?> type, Level level) {
        super(type, level);
    }

    // ---- 当たり判定: モデルの部位ごとに当たる ----
    private final ModelHitboxes hitboxes = new ModelHitboxes(this, MODEL);

    @Override
    public ModelHitboxes hitboxes() {
        return hitboxes;
    }

    /** サーバーでもクライアントでも、移動が終わったあとに毎tick呼ぶ。 */
    @Override
    public void tick() {
        super.tick();
        hitboxes.tick(STEPS, 1);
    }

    /** 歩いたり落ちたりするときの箱。Mobでは getDefaultDimensions に同じことを書く。 */
    @Override
    public EntityDimensions getDimensions(Pose pose) {
        return ModelHitboxes.dimensions(this, MODEL, super.getDimensions(pose));
    }

    /** 部位がたたかれた。ここで部位ごとにダメージを変えられる。 */
    @Override
    public boolean hurtPart(ServerLevel level, String part, DamageSource source, float damage) {
        return hurtServer(level, source, part.startsWith("bulb") ? damage * 2 : damage);
    }

    /** サーバー側で呼ぶと、動き、エフェクト、判定の開始と終了が時間どおりに進む。 */
    public void show() {
        Timelines.start(this, SHOW, Target.NONE, new TimelineRun.Listener() {
            @Override
            public void event(Event e) {
                System.out.println("event " + e.type() + " " + e.name());   // ここで自分の処理をする
            }

            @Override
            public void ended(boolean interrupted) {
                System.out.println("ended " + interrupted);
            }
        });
    }

    @Override
    public boolean isPickable() {
        return !hitboxes.isReady();   // 足元の箱ではなく、部位に当てる
    }

    @Override
    public InteractionResult interact(Player player, InteractionHand hand, Vec3 location) {
        if (!level().isClientSide()) {
            show();
        }
        return InteractionResult.SUCCESS;
    }

    @Override
    protected void defineSynchedData(SynchedEntityData.Builder builder) {
    }

    @Override
    protected void readAdditionalSaveData(ValueInput input) {
    }

    @Override
    protected void addAdditionalSaveData(ValueOutput output) {
    }

    @Override
    public boolean hurtServer(ServerLevel level, DamageSource source, float damage) {
        System.out.println("hurt " + damage);   // MobやLivingEntityなら、ここは書かずに体力が減る
        return true;
    }
}
