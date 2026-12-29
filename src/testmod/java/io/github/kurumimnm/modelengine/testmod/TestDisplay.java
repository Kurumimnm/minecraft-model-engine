package io.github.kurumimnm.modelengine.testmod;

import net.minecraft.network.syncher.EntityDataAccessor;
import net.minecraft.network.syncher.EntityDataSerializers;
import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.InterpolationHandler;
import net.minecraft.world.entity.LinearInterpolationHandler;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;
import net.minecraft.world.phys.Vec3;

/**
 * Carrier for a model: {@code /summon model_engine_test:display ~ ~ ~ {model:"example:walker",size:1f}}.
 * {@code clip} with {@code time} shows one frozen moment, {@code clip:"loop:sway"} plays a clip,
 * {@code clip:"live"} animates by how the entity moves,
 * {@code patrol:1b} makes the server walk it around a square, {@code spin:14f} turn it by that much a tick, and {@code attach} hangs a model on the socket "lamp".
 */
public final class TestDisplay extends Entity {
    private static final EntityDataAccessor<String> MODEL =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.STRING);
    private static final EntityDataAccessor<Float> SIZE =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.FLOAT);
    private static final EntityDataAccessor<Boolean> HURT =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.BOOLEAN);

    private static final EntityDataAccessor<String> CLIP =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.STRING);
    private static final EntityDataAccessor<Float> TIME =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.FLOAT);
    private static final EntityDataAccessor<String> ATTACH =
            SynchedEntityData.defineId(TestDisplay.class, EntityDataSerializers.STRING);

    private float spin;
    private boolean patrol;
    private int patrolTicks;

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

    public String clip() {
        return entityData.get(CLIP);
    }

    public float time() {
        return entityData.get(TIME);
    }

    public String attachedModel() {
        return entityData.get(ATTACH);
    }

    @Override
    protected InterpolationHandler createInterpolationHandler() {
        return LinearInterpolationHandler.create(this, 3);
    }

    public boolean hurtOverlay() {
        return entityData.get(HURT);
    }

    @Override
    public void tick() {
        if (!level().isClientSide() && spin != 0) {
            setYRot(getYRot() + spin);
        }
        if (level().isClientSide() || !patrol) {
            return;
        }
        // three seconds ahead, one second of rest, a quarter turn on the spot
        int t = patrolTicks++ % 100;
        if (t < 60) {
            double speed = 2.5 / 20 * Math.min(1, Math.min(t + 1, 60 - t) / 8.0);
            setPos(position().add(Vec3.directionFromRotation(0, getYRot()).scale(speed)));
        } else if (t >= 80) {
            setYRot(getYRot() + 4.5f);
        }
    }

    @Override
    protected void defineSynchedData(SynchedEntityData.Builder builder) {
        builder.define(MODEL, "example:gallery").define(SIZE, 1f).define(HURT, false)
                .define(CLIP, "").define(TIME, 0f).define(ATTACH, "");
    }

    @Override
    protected void readAdditionalSaveData(ValueInput input) {
        entityData.set(MODEL, input.getStringOr("model", "example:gallery"));
        entityData.set(SIZE, input.getFloatOr("size", 1));
        entityData.set(HURT, input.getBooleanOr("hurt", false));
        entityData.set(CLIP, input.getStringOr("clip", ""));
        entityData.set(TIME, input.getFloatOr("time", 0));
        entityData.set(ATTACH, input.getStringOr("attach", ""));
        spin = input.getFloatOr("spin", 0);
        patrol = input.getBooleanOr("patrol", false);
    }

    @Override
    protected void addAdditionalSaveData(ValueOutput output) {
        output.putString("model", model());
        output.putFloat("size", size());
        output.putBoolean("hurt", hurtOverlay());
        output.putString("clip", clip());
        output.putFloat("time", time());
        output.putString("attach", attachedModel());
        output.putFloat("spin", spin);
        output.putBoolean("patrol", patrol);
    }

    @Override
    public boolean hurtServer(ServerLevel level, DamageSource source, float damage) {
        return false;
    }
}
