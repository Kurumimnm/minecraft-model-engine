package io.github.kurumimnm.modelengine.client.engine.render;

import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import io.github.kurumimnm.modelengine.engine.mob.MobDefinition;
import io.github.kurumimnm.modelengine.engine.mob.ModelMob;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import org.joml.Quaternionf;

/** Draws a {@link ModelMob}: standing, walking, turning and dying by its {@code mob.json}, red when it is hurt. */
public class ModelMobRenderer<T extends ModelMob> extends ModelEntityRenderer<T> {
    public ModelMobRenderer(EntityRendererProvider.Context context) {
        super(context);
    }

    @Override
    protected Identifier model(T entity) {
        return entity.model();
    }

    @Override
    protected void animate(T entity, ModelInstance model, float partialTick) {
        MobDefinition d = entity.definition();
        Locomotion steps = entity.steps();
        if (d == null || steps == null) {
            return;
        }
        double now = age(entity, partialTick);
        float speed = (float) entity.position().subtract(entity.oldPosition()).horizontalDistance() * 20;
        if (!entity.isDeadOrDying()) {
            steps.update(model.animator(), now, speed, Mth.wrapDegrees(ModelHitboxes.yaw(entity, 1) - ModelHitboxes.yaw(entity, 0)) * 20);
        }
        model.animator().apply(now, model.pose());
        if (entity.isDeadOrDying()) {
            float since = Math.max(0, entity.deathTime + partialTick - 1);
            AnimationClip death = d.clips().death() == null ? null : model.model().clips().get(d.clips().death());
            if (death != null) {
                death.sample(since / 20, (float) Mth.smoothstep(Math.min(1, since / 4)), model.pose());
            } else {
                fall(model.pose(), (float) Math.toRadians(90) * Math.min(1, Mth.sqrt(since / 20 * 1.6f)));
            }
        }
    }

    /** Falls over on its side, as the mobs of the game do. */
    private static void fall(Pose pose, float angle) {
        Quaternionf q = new Quaternionf().rotationZ(angle);
        for (int b = 0; b < pose.rotation.length; b++) {
            if (pose.model().bones().get(b).parent() < 0) {
                pose.rotation[b].premul(q);
                q.transform(pose.translation[b]);
            }
        }
    }

    @Override
    protected void decorate(T entity, ModelRenderState state, float partialTick) {
        if (entity.hurtTime > 0 || entity.deathTime > 0) {
            state.overlay = OverlayTexture.pack(OverlayTexture.u(0), OverlayTexture.v(true));
        }
    }
}
