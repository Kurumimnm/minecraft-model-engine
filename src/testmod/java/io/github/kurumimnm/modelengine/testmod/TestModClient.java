package io.github.kurumimnm.modelengine.testmod;

import io.github.kurumimnm.modelengine.client.engine.render.ModelEntityRenderer;
import io.github.kurumimnm.modelengine.client.engine.render.ModelInstance;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRenderState;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.animation.FollowChain;
import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.animation.PeriodicMotion;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.client.event.EntityRenderersEvent;
import org.joml.Vector3f;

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

    /** Everything that moves one live display: steps by speed, a hovering lamp and a trailing tail. */
    private record Driver(Locomotion steps, PeriodicMotion hover, FollowChain tail) {
        static Driver of(ModelInstance m) {
            ModelDefinition d = m.model().definition();
            return new Driver(new Locomotion("idle", "move", "turn", 0.25f, 2.5f, 0.3f, 20),
                    new PeriodicMotion(d.boneIndex("bulb"), false, new Vector3f(0, 1, 0), 0.02f, 1.7f, 0),
                    new FollowChain(d, new int[] {d.boneIndex("tail_1"), d.boneIndex("tail_2"), d.boneIndex("tail_3"),
                            d.boneIndex("tail_4")}, 0.09f, 1, (float) Math.toRadians(60)));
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
        protected float margin(TestDisplay entity) {
            return entity.attachedModel().isEmpty() ? 0 : 3 * Math.abs(entity.size());
        }

        @Override
        protected void animate(TestDisplay entity, ModelInstance model, float partialTick) {
            if (entity.clip().isEmpty() || model.model().isPlaceholder()) {
                return;
            }
            if (entity.clip().startsWith("loop:")) {
                model.animator().play(entity.clip().substring(5), 0, 0);
                model.animator().apply(age(entity, partialTick), model.pose());
                return;
            }
            if (!entity.clip().equals("live")) {
                AnimationClip clip = model.model().clips().get(entity.clip());
                if (clip != null) {
                    clip.sample(entity.time(), model.pose());
                }
                return;
            }
            Driver d = model.controller(Driver::of);
            double now = age(entity, partialTick);
            double speed = entity.position().subtract(entity.oldPosition()).horizontalDistance() * 20;
            d.steps.update(model.animator(), now, (float) speed,
                    Mth.wrapDegrees(entity.getYRot() - entity.yRotO) * 20);
            model.animator().apply(now, model.pose());
            d.hover.apply(now, model.pose());
            d.tail.apply(now, facing(entity, partialTick), model.pose());
        }

        @Override
        protected void decorate(TestDisplay entity, ModelRenderState state, float partialTick) {
            if (entity.hurtOverlay()) {
                state.overlay = OverlayTexture.pack(OverlayTexture.u(0), OverlayTexture.v(true));
            }
            if (!entity.attachedModel().isEmpty()) {
                ModelRenderState other = new ModelInstance(Identifier.parse(entity.attachedModel())).extract();
                other.light = state.light;
                state.attach("lamp", other);
            }
        }
    }
}
