package io.github.kurumimnm.modelengine.testmod;

import io.github.kurumimnm.modelengine.engine.mob.ModelMob;
import net.minecraft.network.syncher.EntityDataAccessor;
import net.minecraft.network.syncher.EntityDataSerializers;
import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;

/** Any model with a mob.json, alive: {@code /summon model_engine_test:mob ~ ~ ~ {model:"example:shell_roller"}}. */
public final class TestMob extends ModelMob {
    private static final EntityDataAccessor<String> MODEL = SynchedEntityData.defineId(TestMob.class, EntityDataSerializers.STRING);

    public TestMob(EntityType<? extends TestMob> type, Level level) {
        super(type, level);
    }

    @Override
    public Identifier model() {
        Identifier id = entityData == null || entityData.get(MODEL).isEmpty() ? null : Identifier.tryParse(entityData.get(MODEL));
        return id == null ? super.model() : id;
    }

    @Override
    protected void defineSynchedData(SynchedEntityData.Builder builder) {
        super.defineSynchedData(builder);
        builder.define(MODEL, "");
    }

    @Override
    protected void readAdditionalSaveData(ValueInput input) {
        super.readAdditionalSaveData(input);
        entityData.set(MODEL, input.getStringOr("model", ""));
    }

    @Override
    protected void addAdditionalSaveData(ValueOutput output) {
        super.addAdditionalSaveData(output);
        output.putString("model", entityData.get(MODEL));
    }
}
