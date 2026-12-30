package com.example.mymod;

import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.MobCategory;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.registries.DeferredHolder;
import net.neoforged.neoforge.registries.DeferredRegister;

@Mod("mymod")
public final class MyMod {
    private static final DeferredRegister.Entities ENTITIES = DeferredRegister.createEntities("mymod");
    public static final DeferredHolder<EntityType<?>, EntityType<Robot>> ROBOT = ENTITIES.registerEntityType(
            "robot", Robot::new, MobCategory.MISC, b -> b.sized(1.5f, 2f).clientTrackingRange(10).updateInterval(1));

    public MyMod(IEventBus modBus) {
        ENTITIES.register(modBus);
    }
}
