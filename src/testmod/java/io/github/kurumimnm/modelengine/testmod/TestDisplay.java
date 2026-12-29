package io.github.kurumimnm.modelengine.testmod;

import net.minecraft.network.syncher.EntityDataAccessor;
import net.minecraft.network.syncher.EntityDataSerializers;
import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;

/** Motionless carrier for a model: {@code /summon model_engine_test:display ~ ~ ~ {model:"example:gallery",size:1f}}. */
public final class TestDisplay extends Entity {
    private static final EntityDataAccessor<String> MODEL =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.STRING);
    private static final EntityDataAccessor<Float> SIZE =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.FLOAT);
    private static final EntityDataAccessor<Boolean> HURT =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.BOOLEAN);

    public TestDisplay(EntityType<?> type, Level level) {
        super(type, level);
        noPhysics = true;
    }

    public String model() {
        return entityData.get(MODEL);
    }

    public float size() {
        return entityData.get(SIZE);
    }

    public boolean hurtOverlay() {
        return entityData.get(HURT);
    }

    @Override
    public void tick() {
    }

    @Override
    protected void defineSynchedData(SynchedEntityData.Builder builder) {
        builder.define(MODEL, "example:gallery").define(SIZE, 1f).define(HURT, false);
    }

    @Override
    protected void readAdditionalSaveData(ValueInput input) {
        entityData.set(MODEL, input.getStringOr("model", "example:gallery"));
        entityData.set(SIZE, input.getFloatOr("size", 1));
        entityData.set(HURT, input.getBooleanOr("hurt", false));
    }

    @Override
    protected void addAdditionalSaveData(ValueOutput output) {
        output.putString("model", model());
        output.putFloat("size", size());
        output.putBoolean("hurt", hurtOverlay());
    }

    @Override
    public boolean hurtServer(ServerLevel level, DamageSource source, float damage) {
        return false;
    }
}
