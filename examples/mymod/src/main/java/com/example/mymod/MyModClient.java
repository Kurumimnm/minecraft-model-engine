package com.example.mymod;

import io.github.kurumimnm.modelengine.client.engine.render.ModelEntityRenderer;
import io.github.kurumimnm.modelengine.client.engine.render.ModelInstance;
import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.resources.Identifier;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.neoforge.client.event.EntityRenderersEvent;

@Mod(value = "mymod", dist = Dist.CLIENT)
public final class MyModClient {
    public MyModClient(IEventBus modBus) {
        modBus.addListener(EntityRenderersEvent.RegisterRenderers.class,
                e -> e.registerEntityRenderer(MyMod.ROBOT.get(), RobotRenderer::new));
    }

    static final class RobotRenderer extends ModelEntityRenderer<Robot> {
        private static final Identifier MODEL = Identifier.fromNamespaceAndPath("mymod", "robot");
        // クリップ名3つ、切り替え秒数、moveクリップの速さ（ブロック/秒）、移動とみなす速さ、旋回とみなす速さ（度/秒）
        private static final Locomotion STEPS = new Locomotion("idle", "move", "turn", 0.25f, 2.5f, 0.3f, 20);

        RobotRenderer(EntityRendererProvider.Context context) {
            super(context);
        }

        @Override
        protected Identifier model(Robot entity) {
            return MODEL;
        }

        @Override
        protected void animate(Robot entity, ModelInstance model, float partialTick) {
            double now = age(entity, partialTick);
            double speed = entity.position().subtract(entity.oldPosition()).horizontalDistance() * 20;
            STEPS.update(model.animator(), now, (float) speed, 0);
            model.animator().apply(now, model.pose());
        }
    }
}
