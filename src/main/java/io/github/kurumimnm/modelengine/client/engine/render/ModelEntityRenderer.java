package io.github.kurumimnm.modelengine.client.engine.render;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.math.Axis;
import io.github.kurumimnm.modelengine.client.ClientConfig;
import io.github.kurumimnm.modelengine.client.engine.vfx.Performances;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.vfx.Anchor;
import io.github.kurumimnm.modelengine.engine.vfx.Figure;
import java.util.Map;
import java.util.WeakHashMap;
import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.culling.Frustum;
import net.minecraft.client.renderer.entity.EntityRenderer;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.entity.state.EntityRenderState;
import net.minecraft.client.renderer.state.level.CameraRenderState;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import org.joml.Matrix4f;
import org.joml.Quaternionf;
import org.joml.Vector3f;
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
     * Sets the local bone transforms of {@code model.pose()} for this moment, normally with {@code model.animator()}.
     * Called on the rest pose, possibly more than once per frame, so it must go by the time and not count calls.
     */
    protected void animate(T entity, ModelInstance model, float partialTick) {
    }

    /** What is playing, for the clips in which {@code mob.json} wants head and feet left alone. */
    protected @Nullable String clip(T entity, ModelInstance model) {
        ModelHitboxes.Playing p = Performances.playing(entity);
        return p == null ? model.animator().current() : p.clip();
    }

    /** How far the drawn parts may reach beyond the model itself, in blocks; for attached models. */
    protected float margin(T entity) {
        return 0;
    }

    /** Seconds this entity has existed on this side. */
    protected static double age(Entity entity, float partialTick) {
        return (entity.tickCount + partialTick) / 20.0;
    }

    /** How the model is turned in the world. Entities look along +Z at yaw 0, models along -Z. */
    protected static Quaternionf facing(Entity entity, float partialTick) {
        return Axis.YP.rotationDegrees(180 - ModelHitboxes.yaw(entity, partialTick));
    }

    /** World position of a socket as it is drawn, or null without that socket. */
    public @Nullable Vec3 socket(T entity, String name, float partialTick) {
        Anchor a = anchor(entity, name, partialTick);
        return a == null ? null : new Vec3(a.x(), a.y(), a.z());
    }

    /** Place, rotation and size of a socket as it is drawn, or null without that socket. */
    public @Nullable Anchor anchor(T entity, String name, float partialTick) {
        ModelInstance i = posed(entity, partialTick);
        ModelDefinition.Socket s = i.model().definition().socket(name);
        if (s == null) {
            return null;
        }
        Matrix4f m = root(entity, partialTick, new Matrix4f()).mul(i.pose().socket(s, new Matrix4f()));
        Vector3f p = m.getTranslation(new Vector3f());
        Vec3 at = position(entity, partialTick);
        return new Anchor(at.x + p.x, at.y + p.y, at.z + p.z, m.getUnnormalizedRotation(new Quaternionf()).normalize(),
                (float) Math.cbrt(Math.abs(m.determinant3x3())));
    }

    /** The model as it is drawn now, to be left behind as an afterimage. Attached models are not part of it. */
    public Figure figure(T entity, float partialTick) {
        ModelInstance i = posed(entity, partialTick);
        Vec3 at = position(entity, partialTick);
        LoadedModel model = i.model();
        return new Figure(at.x, at.y, at.z, root(entity, partialTick, new Matrix4f()), model.geometry(), i.pose().snapshot(), model::picture);
    }

    /** The drawn position: old and new position blended, as in extractRenderState. */
    private static Vec3 position(Entity entity, float partialTick) {
        return new Vec3(Mth.lerp(partialTick, entity.xOld, entity.getX()),
                Mth.lerp(partialTick, entity.yOld, entity.getY()), Mth.lerp(partialTick, entity.zOld, entity.getZ()));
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
        long begin = RenderStats.begin();
        ModelInstance i = instance(entity);
        i.pose().reset();
        animate(entity, i, partialTick);
        Performances.animate(entity, i, partialTick);
        i.pose().update();
        if (entity instanceof LivingEntity living) {
            i.natural.apply(living, i, clip(entity, i), scale(entity), partialTick);
        }
        RenderStats.end(RenderStats.Phase.POSE, begin);
        return i;
    }

    /** Model to entity space. */
    private Matrix4f root(T entity, float partialTick, Matrix4f out) {
        return out.rotation(facing(entity, partialTick)).scale(scale(entity));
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
        return new AABB(b[0], b[1], b[2], b[3], b[4], b[5]).inflate(margin(entity)).move(position(entity, partialTick));
    }

    /** Roughly how high the posed model is on the screen, going by the diagonal of its bounds. */
    private static float pixels(ModelInstance i, Matrix4f root, double distance) {
        float[] b = i.model().geometry().bounds(i.pose().snapshot(), root);
        double size = Math.hypot(Math.hypot(b[3] - b[0], b[4] - b[1]), b[5] - b[2]) / Math.sqrt(3);
        Minecraft mc = Minecraft.getInstance();
        double half = Math.tan(Math.toRadians(mc.gameRenderer.mainCamera().getFov()) / 2);
        return (float) (size * mc.getWindow().getHeight() / (2 * half * Math.max(distance - size / 2, 0.05)));
    }

    @Override
    public State createRenderState() {
        return new State();
    }

    @Override
    public void extractRenderState(T entity, State state, float partialTick) {
        super.extractRenderState(entity, state, partialTick);
        root(entity, partialTick, state.root);
        ModelInstance i = posed(entity, partialTick);
        float detail = ClientConfig.LEVEL_OF_DETAIL.get().floatValue();
        state.model = i.model().levels() == 1 || detail <= 0 ? i.extract()
                : i.extract(pixels(i, state.root, Math.sqrt(state.distanceToCameraSq)) / detail);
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
