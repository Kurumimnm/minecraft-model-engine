package io.github.kurumimnm.modelengine.client.engine.render;

import io.github.kurumimnm.modelengine.engine.animation.Reach;
import io.github.kurumimnm.modelengine.engine.mob.MobDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.util.ArrayList;
import java.util.List;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.util.Mth;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.level.Level;
import net.minecraft.world.phys.shapes.VoxelShape;
import org.joml.Matrix4f;
import org.joml.Vector3f;
import org.jspecify.annotations.Nullable;

/** What a living model does besides its clips, by its {@code mob.json}: looks where its entity looks, and stands on steps and slopes. */
final class Natural {
    private static final float QUICK = 14;

    private @Nullable MobDefinition settings;
    private @Nullable ModelDefinition model;
    private int[] neck = {};
    private final List<Reach.Leg> legs = new ArrayList<>();
    private float[] ground = {};
    private float free = 1;
    private double then = Double.NaN;

    void apply(LivingEntity entity, ModelInstance instance, @Nullable String clip, float scale, float partialTick) {
        MobDefinition d = MobDefinition.CLIENT.get(instance.id());
        ModelDefinition m = instance.model().definition();
        if (d != settings || m != model) {
            settle(d, m);
        }
        if (d == null || neck.length == 0 && legs.isEmpty() || entity.isDeadOrDying() || !(scale > 0)) {
            return;
        }
        double now = (entity.tickCount + partialTick) / 20.0;
        // drawn several times a frame, or after a long while out of sight
        float step = Double.isNaN(then) || now < then || now - then > 0.5 ? 1 : 1 - (float) Math.exp(-QUICK * (now - then));
        then = now;
        free += ((d.still().contains(clip == null ? "" : clip) ? 0 : 1) - free) * step;
        if (d.look() != null && free > 0.01f) {
            float[] to = d.look().turn(entity, partialTick);
            Reach.look(instance.pose(), neck, to[0] * free, to[1] * free);
        }
        if (!legs.isEmpty()) {
            stand(entity, instance.pose(), scale, partialTick, step);
        }
    }

    private void settle(@Nullable MobDefinition d, ModelDefinition m) {
        settings = d;
        model = m;
        legs.clear();
        neck = d == null || d.look() == null ? new int[0] : d.look().bones().stream().mapToInt(m::boneIndex).filter(i -> i >= 0).toArray();
        if (d != null) {
            for (MobDefinition.Leg l : d.legs()) {
                int upper = m.boneIndex(l.upper());
                int lower = m.boneIndex(l.lower());
                if (upper >= 0 && lower >= 0) {
                    legs.add(new Reach.Leg(m, upper, lower, l.foot() == null ? -1 : m.boneIndex(l.foot()), l.tip()));
                }
            }
        }
        ground = new float[legs.size()];
        then = Double.NaN;
    }

    private void stand(LivingEntity entity, Pose pose, float scale, float partialTick, float step) {
        double x = Mth.lerp(partialTick, entity.xOld, entity.getX());
        double y = Mth.lerp(partialTick, entity.yOld, entity.getY());
        double z = Mth.lerp(partialTick, entity.zOld, entity.getZ());
        Matrix4f root = new Matrix4f().rotation(ModelEntityRenderer.facing(entity, partialTick)).scale(scale);
        float lowest = 0;
        for (int i = 0; i < ground.length; i++) {
            Reach.Leg leg = legs.get(i);
            float most = leg.length * 0.6f;
            float to = 0;
            if (entity.onGround() && !entity.isPassenger()) {
                Vector3f p = root.transformPosition(leg.tip(pose));
                to = (float) (ground(entity.level(), x + p.x, z + p.z, y, most * scale) / scale);
            }
            ground[i] += (to * free - ground[i]) * step;
            lowest = Math.min(lowest, ground[i]);
        }
        if (lowest < -1e-4f) {
            // the body comes down until the lowest foot reaches
            Vector3f down = new Vector3f(0, lowest, 0);
            for (int b = 0; b < pose.translation.length; b++) {
                if (pose.model().bones().get(b).parent() < 0) {
                    pose.translation[b].add(down);
                }
            }
            pose.update();
        }
        for (int i = 0; i < ground.length; i++) {
            legs.get(i).lift(pose, ground[i] - lowest);
        }
    }

    /** How much higher the ground is there than {@code y}; 0 where it is out of reach, such as beside a cliff or in a wall. */
    private static double ground(Level level, double x, double z, double y, double reach) {
        BlockPos.MutableBlockPos at = new BlockPos.MutableBlockPos();
        for (int by = Mth.floor(y + reach); by >= Mth.floor(y - reach) - 1; by--) {
            at.set(Mth.floor(x), by, Mth.floor(z));
            VoxelShape shape = level.getBlockState(at).getCollisionShape(level, at);
            double top = shape.isEmpty() ? Double.NEGATIVE_INFINITY : by + shape.max(Direction.Axis.Y, z - at.getZ(), x - at.getX());
            if (top > Double.NEGATIVE_INFINITY) {
                return Math.abs(top - y) <= reach ? top - y : 0;
            }
        }
        return 0;
    }
}
