package io.github.kurumimnm.modelengine;

import com.mojang.logging.LogUtils;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload;
import io.github.kurumimnm.modelengine.engine.combat.TimelineRegistry;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.hitbox.HitboxRegistry;
import io.github.kurumimnm.modelengine.engine.mob.MobDefinition;
import io.github.kurumimnm.modelengine.engine.sound.ModelSounds;
import net.minecraft.resources.Identifier;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.common.NeoForge;
import net.neoforged.neoforge.event.AddServerReloadListenersEvent;
import net.neoforged.neoforge.network.event.RegisterPayloadHandlersEvent;
import org.slf4j.Logger;

/** Entry point. Common code only: nothing here may touch client classes. */
@Mod(ModelEngine.MOD_ID)
public final class ModelEngine {
    public static final String MOD_ID = "model_engine";
    public static final Logger LOGGER = LogUtils.getLogger();

    public ModelEngine(IEventBus modBus) {
        modBus.addListener(RegisterPayloadHandlersEvent.class, event -> event.registrar("1")
                .playToClient(PerformancePayload.Start.TYPE, PerformancePayload.Start.CODEC)
                .playToClient(PerformancePayload.Stop.TYPE, PerformancePayload.Stop.CODEC));
        NeoForge.EVENT_BUS.addListener(AddServerReloadListenersEvent.class, event -> {
            event.addListener(Identifier.fromNamespaceAndPath(MOD_ID, "timelines"), TimelineRegistry.INSTANCE);
            event.addListener(Identifier.fromNamespaceAndPath(MOD_ID, "hitboxes"), HitboxRegistry.SERVER);
            event.addListener(Identifier.fromNamespaceAndPath(MOD_ID, "sounds"), ModelSounds.SERVER);
            event.addListener(Identifier.fromNamespaceAndPath(MOD_ID, "mobs"), MobDefinition.SERVER);
        });
        Timelines.register(NeoForge.EVENT_BUS);
        LOGGER.info("Model Engine loaded");
    }
}
