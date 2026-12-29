package io.github.kurumimnm.modelengine.client;

import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRegistry;
import net.minecraft.resources.Identifier;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.client.event.AddClientReloadListenersEvent;

/** Client entry point; never loaded on a dedicated server. */
@Mod(value = ModelEngine.MOD_ID, dist = Dist.CLIENT)
public final class ModelEngineClient {
    public ModelEngineClient(IEventBus modBus) {
        modBus.addListener(AddClientReloadListenersEvent.class, event -> event.addListener(
                Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, "models"), ModelRegistry.INSTANCE));
    }
}
