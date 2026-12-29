package io.github.kurumimnm.modelengine.client.engine.render;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.math.Axis;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.util.Map;
import java.util.WeakHashMap;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.culling.Frustum;
import net.minecraft.client.renderer.entity.EntityRenderer;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.entity.state.EntityRenderState;
import net.minecraft.client.renderer.state.level.CameraRenderState;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import org.joml.Matrix4f;
import org.jspecify.annotations.Nullable;

/**
 * Draws any entity with an engine model. Visibility is decided by the posed model, not by the hitbox, so large
 * models do not vanish when their centre leaves the screen.
 */
public abstract class ModelEntityRenderer<T extends Entity> extends EntityRenderer<T, ModelEntityRenderer.State> {
    public static final class State extends EntityRenderState {
        @Nullable
        ModelRenderState model;
        final Matrix4f root = new Matrix4f();
    }

    // the renderer is recreated on reload and entities disappear at any time, so neither side may hold the other
    private final Map<T, ModelInstance> instances = new WeakHashMap<>();

    protected ModelEntityRenderer(EntityRendererProvider.Context context) {
        super(context);
    }

    protected abstract Identifier model(T entity);

    protected float scale(T entity) {
        return 1;
    }

    /**
     * Sets the local bone transforms for this moment. Called on the rest pose, possibly more than once per frame,
     * so it must depend on the time only and not count calls.
     */
    protected void animate(T entity, Pose pose, float partialTick) {
    }

    /** Last changes before drawing, such as tint or overlay. */
    protected void decorate(T entity, ModelRenderState state, float partialTick) {
    }

    protected final ModelInstance instance(T entity) {
        ModelInstance i = instances.computeIfAbsent(entity, e -> new ModelInstance(model(e)));
        i.setModel(model(entity));
        return i;
    }

    private ModelInstance posed(T entity, float partialTick) {
        ModelInstance i = instance(entity);
        i.pose().reset();
        animate(entity, i.pose(), partialTick);
        i.pose().update();
        return i;
    }

    /** Model to entity space. Entities look along +Z at yaw 0, models along -Z. */
    private Matrix4f root(T entity, float partialTick, Matrix4f out) {
        return out.rotation(Axis.YP.rotationDegrees(180 - entity.getViewYRot(partialTick))).scale(scale(entity));
    }

    @Override
    public boolean shouldRender(T entity, Frustum frustum, double camX, double camY, double camZ, float partialTick) {
        AABB box = getBoundingBoxForCulling(entity, partialTick);
        // same rule as Entity.shouldRenderAtSqrDistance, with the size and the nearest point of the model
        double range = Math.max(box.getSize(), entity.getBoundingBox().getSize()) * 64 * Entity.getViewScale();
        return box.distanceToSqr(new Vec3(camX, camY, camZ)) < range * range && frustum.isVisible(box);
    }

    @Override
    protected AABB getBoundingBoxForCulling(T entity, float partialTick) {
        ModelInstance i = posed(entity, partialTick);
        float[] b = i.model().geometry().bounds(i.pose().snapshot(), root(entity, partialTick, new Matrix4f()));
        // the drawn position: old and new position blended, as in extractRenderState
        return new AABB(b[0], b[1], b[2], b[3], b[4], b[5]).move(Mth.lerp(partialTick, entity.xOld, entity.getX()),
                Mth.lerp(partialTick, entity.yOld, entity.getY()), Mth.lerp(partialTick, entity.zOld, entity.getZ()));
    }

    @Override
    public State createRenderState() {
        return new State();
    }

    @Override
    public void extractRenderState(T entity, State state, float partialTick) {
        super.extractRenderState(entity, state, partialTick);
        root(entity, partialTick, state.root);
        state.model = posed(entity, partialTick).extract();
        state.model.light = state.lightCoords;
        decorate(entity, state.model, partialTick);
    }

    @Override
    public void submit(State state, PoseStack poseStack, SubmitNodeCollector collector, CameraRenderState camera) {
        if (state.model != null && !state.isInvisible) {
            poseStack.pushPose();
            poseStack.mulPose(state.root);
            state.model.submit(poseStack, collector);
            poseStack.popPose();
        }
        super.submit(state, poseStack, collector, camera);
    }
}
