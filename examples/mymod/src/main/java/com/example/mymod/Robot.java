package com.example.mymod;

import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.combat.TimelineRun;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;
import net.minecraft.world.phys.Vec3;

public final class Robot extends Entity {
    private static final Identifier SHOW = Identifier.fromNamespaceAndPath("mymod", "show");

    public Robot(EntityType<?> type, Level level) {
        super(type, level);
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
        return true;   // 右クリックの対象になる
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
        return false;
    }
}
