package io.github.kurumimnm.modelengine.client;

import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.client.engine.hitbox.HitboxDebugRenderer;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRegistry;
import io.github.kurumimnm.modelengine.client.engine.vfx.EffectRegistry;
import io.github.kurumimnm.modelengine.client.engine.vfx.Performances;
import io.github.kurumimnm.modelengine.client.engine.viewer.ViewerScreen;
import io.github.kurumimnm.modelengine.engine.hitbox.HitboxRegistry;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import net.minecraft.resources.Identifier;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.ModContainer;
import net.neoforged.fml.common.Mod;
import net.neoforged.fml.config.ModConfig;
import net.neoforged.neoforge.client.event.AddClientReloadListenersEvent;
import net.neoforged.neoforge.client.event.RegisterDebugRenderersEvent;
import net.neoforged.neoforge.common.NeoForge;

/** Client entry point; never loaded on a dedicated server. */
@Mod(value = ModelEngine.MOD_ID, dist = Dist.CLIENT)
public final class ModelEngineClient {
    public ModelEngineClient(IEventBus modBus, ModContainer container) {
        container.registerConfig(ModConfig.Type.CLIENT, ClientConfig.SPEC);
        Performances.register(modBus, NeoForge.EVENT_BUS);
        ViewerScreen.register(modBus, NeoForge.EVENT_BUS);
        modBus.addListener(AddClientReloadListenersEvent.class, event -> {
            event.addListener(Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, "models"), ModelRegistry.INSTANCE);
            event.addListener(Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, "effects"), EffectRegistry.INSTANCE);
            event.addListener(Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, "hitboxes"), HitboxRegistry.CLIENT);
        });
        ModelHitboxes.clientTimeline = Performances::playing;
        modBus.addListener(RegisterDebugRenderersEvent.class, event -> event.register(HitboxDebugRenderer::new));
    }
}
