package io.github.kurumimnm.modelengine.testmod;

import net.minecraft.core.registries.Registries;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.MobCategory;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.registries.DeferredHolder;
import net.neoforged.neoforge.registries.DeferredRegister;

@Mod(TestMod.MOD_ID)
public final class TestMod {
    public static final String MOD_ID = "model_engine_test";
    private static final DeferredRegister.Entities ENTITIES = DeferredRegister.createEntities(MOD_ID);
    public static final DeferredHolder<EntityType<?>, EntityType<TestDisplay>> DISPLAY = ENTITIES.registerEntityType(
            "display", TestDisplay::new, MobCategory.MISC, b -> b.sized(0.5f, 0.5f).clientTrackingRange(16).updateInterval(1));

    public TestMod(IEventBus modBus) {
        ENTITIES.register(modBus);
        TestCommand.register();
    }
}
