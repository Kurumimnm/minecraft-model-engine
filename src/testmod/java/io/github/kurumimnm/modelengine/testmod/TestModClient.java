package io.github.kurumimnm.modelengine.testmod;

import io.github.kurumimnm.modelengine.client.engine.render.ModelEntityRenderer;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRenderState;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.resources.Identifier;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.client.event.EntityRenderersEvent;

@Mod(value = TestMod.MOD_ID, dist = Dist.CLIENT)
public final class TestModClient {
    public TestModClient(IEventBus modBus) {
        modBus.addListener(EntityRenderersEvent.RegisterRenderers.class,
                event -> event.registerEntityRenderer(TestMod.DISPLAY.get(), DisplayRenderer::new));
        String script = System.getProperty("model_engine.check");
        if (script != null) {
            new GameCheck(script).register();
        }
    }

    static final class DisplayRenderer extends ModelEntityRenderer<TestDisplay> {
        DisplayRenderer(EntityRendererProvider.Context context) {
            super(context);
        }

        @Override
        protected Identifier model(TestDisplay entity) {
            return Identifier.parse(entity.model());
        }

        @Override
        protected float scale(TestDisplay entity) {
            return entity.size();
        }

        @Override
        protected void decorate(TestDisplay entity, ModelRenderState state, float partialTick) {
            if (entity.hurtOverlay()) {
                state.overlay = OverlayTexture.pack(OverlayTexture.u(0), OverlayTexture.v(true));
            }
        }
    }
}
