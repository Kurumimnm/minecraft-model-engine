package com.example.mymod;

import io.github.kurumimnm.modelengine.client.engine.render.ModelEntityRenderer;
import io.github.kurumimnm.modelengine.client.engine.render.ModelInstance;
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
        RobotRenderer(EntityRendererProvider.Context context) {
            super(context);
        }

        @Override
        protected Identifier model(Robot entity) {
            return Robot.MODEL;
        }

        @Override
        protected void animate(Robot entity, ModelInstance model, float partialTick) {
            double now = age(entity, partialTick);
            double speed = entity.position().subtract(entity.oldPosition()).horizontalDistance() * 20;
            Robot.STEPS.update(model.animator(), now, (float) speed, 0);
            model.animator().apply(now, model.pose());
        }
    }
}
