package io.github.kurumimnm.modelengine.engine.hitbox;

import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.mob.MobDefinition;
import io.github.kurumimnm.modelengine.engine.sound.ModelSounds;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;
import java.util.function.Predicate;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityDimensions;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.phys.AABB;
import net.neoforged.neoforge.entity.PartEntity;
import org.joml.Matrix3f;
import org.joml.Vector3f;
import org.jspecify.annotations.Nullable;

/**
 * Boxes that follow the parts of a model through its motions, so that an entity is hit where it is seen.
 *
 * <pre>
 * class Beast extends Monster implements Hittable {
 *     private final ModelHitboxes hitboxes = new ModelHitboxes(this, MODEL);
 *     public ModelHitboxes hitboxes()  { return hitboxes; }
 *     public boolean isPickable()      { return !hitboxes.isReady(); }     // the parts are hit, not the box around the feet
 *     public void tick()               { super.tick(); hitboxes.tick(STEPS, 1); }
 * }
 * </pre>
 * {@code tick} belongs on both sides. Clips of a running timeline go before everything else by themselves.
 */
public final class ModelHitboxes {
    /** What is playing, and since how many seconds. */
    public record Playing(String clip, double time) {
    }

    /** Set by the client, which knows its timelines from messages. */
    public static Function<Entity, @Nullable Playing> clientTimeline = e -> null;

    private static final double FADE = 0.15;
    private static final float GONE = 0.01f;

    private final Entity owner;
    private final Hittable target;
    private @Nullable Identifier model;
    private HitboxPart @Nullable [] parts;
    private float[] now = {};
    private float[] before = {};
    private float[] next = {};
    private @Nullable String clip;
    private double fadeStart = Double.NEGATIVE_INFINITY;
    private @Nullable String steps;
    private double stepTime;
    private double stepClock = Double.NaN;
    private boolean ready;
    private @Nullable HitboxDefinition measured;
    private final ModelSounds.Ear ear = new ModelSounds.Ear();
    private MobDefinition.@Nullable Look look;
    private float @Nullable [] looking;

    /** @param model may be null when it only becomes known later, through {@link #setModel} */
    public <T extends Entity & Hittable> ModelHitboxes(T owner, @Nullable Identifier model) {
        this.owner = owner;
        target = owner;
        this.model = model;
    }

    public void setModel(@Nullable Identifier model) {
        if (model != null && !model.equals(this.model)) {
            this.model = model;
            clip = steps = null;
            now = new float[0];
        }
    }

    /** Size for getDefaultDimensions: what walks through doors and falls into holes. Taken over in the first tick. */
    public static EntityDimensions dimensions(Entity owner, Identifier model, EntityDimensions otherwise) {
        HitboxDefinition d = owner.level() == null ? null : HitboxRegistry.get(owner.level(), model);
        return d == null ? otherwise : EntityDimensions.scalable(d.width(), d.height());
    }

    /** False when the model has no hitboxes; the box of the entity has to do then. */
    public boolean isReady() {
        return ready;
    }

    /** All of them, also those that are not there at the moment. The game keeps this array, so it stays the same. */
    public HitboxPart[] parts() {
        if (parts == null) {
            HitboxDefinition d = model == null ? null : HitboxRegistry.get(owner.level(), model);
            parts = new HitboxPart[model != null && d != null ? d.parts().size() : HitboxDefinition.MAX_PARTS];
            for (int i = 0; i < parts.length; i++) {
                parts[i] = new HitboxPart(owner, target);
                // the same on both sides, and never the number of a real entity
                parts[i].setId(-2 - (owner.getId() * HitboxDefinition.MAX_PARTS + i));
            }
        }
        return parts;
    }

    /** Where the model looks. The head of a living entity can be turned away from its body, so that is asked. */
    public static float yaw(Entity owner, float partialTick) {
        return owner instanceof LivingEntity e ? Mth.rotLerp(partialTick, e.yBodyRotO, e.yBodyRot) : owner.getViewYRot(partialTick);
    }

    /** Goes by how the owner moves, like the renderer does with the same Locomotion. */
    public void tick(Locomotion locomotion, float scale) {
        double time = owner.tickCount / 20.0;
        float speed = (float) owner.position().subtract(owner.oldPosition()).horizontalDistance() * 20;
        String then = locomotion.next(steps, speed, Mth.wrapDegrees(yaw(owner, 1) - yaw(owner, 0)) * 20);
        stepTime = then.equals(steps) && !Double.isNaN(stepClock) ? stepTime + (time - stepClock) * locomotion.rate(then, speed) : 0;
        steps = then;
        stepClock = time;
        tick(then, stepTime, scale);
    }

    /** Puts every part where it is at this moment of a clip. */
    public void tick(@Nullable String clip, double seconds, float scale) {
        HitboxDefinition d = model == null ? null : HitboxRegistry.get(owner.level(), model);
        HitboxPart[] all = parts();
        ready = d != null;
        if (d == null) {
            Arrays.stream(all).forEach(HitboxPart::vanish);
            return;
        }
        if (d != measured) {                // the game measures an entity once, in its constructor, and not with getDefaultDimensions
            measured = d;
            owner.refreshDimensions();
        }
        Playing p = owner.level().isClientSide() ? clientTimeline.apply(owner) : Timelines.playing(owner);
        if (p != null && d.clips().containsKey(p.clip())) {
            clip = p.clip();
            seconds = p.time();
        }
        HitboxDefinition.Clip c = clip == null ? null : d.clips().get(clip);
        if (owner.level().isClientSide() && c != null) {
            ear.tick(owner, model, clip, seconds, c.duration(), c.loop());
        }
        double time = owner.tickCount / 20.0;
        int size = d.rest().length;
        if (now.length != size) {
            now = new float[size];
            before = new float[size];
            next = new float[size];
            fadeStart = Double.NEGATIVE_INFINITY;
        } else if (!Objects.equals(clip, this.clip)) {
            System.arraycopy(now, 0, before, 0, size);
            fadeStart = time;
        }
        this.clip = clip;
        d.sample(clip, seconds, next);
        HitboxDefinition.blend(before, next, (float) Math.clamp((time - fadeStart) / FADE, 0, 1), now);
        MobDefinition mob = MobDefinition.get(owner.level(), model);
        look = mob == null ? null : mob.look();
        looking = look != null && owner instanceof LivingEntity e && !e.isDeadOrDying() && !mob.still().contains(clip == null ? "" : clip) ? look.turn(e, 1) : null;
        place(d, all, scale);
    }

    private void place(HitboxDefinition d, HitboxPart[] all, float scale) {
        // models look along -Z and entities along +Z, as in ModelEntityRenderer
        double angle = Math.toRadians(180 - yaw(owner, 1));
        double cos = Math.cos(angle);
        double sin = Math.sin(angle);
        for (int i = 0; i < all.length; i++) {
            int k = i * 6;
            if (i >= d.parts().size() || now[k + 3] - now[k] < GONE && now[k + 4] - now[k + 1] < GONE && now[k + 5] - now[k + 2] < GONE) {
                all[i].vanish();
                continue;
            }
            float[] b = looking != null && look.has(d.parts().get(i)) ? turned(now, k, look.pivot(), looking[0], looking[1]) : Arrays.copyOfRange(now, k, k + 6);
            double x = (b[0] + b[3]) / 2 * scale;
            double z = (b[2] + b[5]) / 2 * scale;
            double hx = (b[3] - b[0]) / 2 * Math.abs(scale);
            double hz = (b[5] - b[2]) / 2 * Math.abs(scale);
            double y = Math.min(b[1] * scale, b[4] * scale);
            all[i].place(d.parts().get(i), owner.getX() + x * cos + z * sin, owner.getY() + y, owner.getZ() - x * sin + z * cos,
                    hx * Math.abs(cos) + hz * Math.abs(sin), (b[4] - b[1]) * Math.abs(scale), hx * Math.abs(sin) + hz * Math.abs(cos));
        }
    }

    /** The box around a box that is turned about a point, as the head is in Reach. Degrees of the game. */
    static float[] turned(float[] boxes, int k, float[] pivot, float yaw, float pitch) {
        Matrix3f m = new Matrix3f().rotationY((float) Math.toRadians(-yaw)).rotateX((float) Math.toRadians(-pitch));
        Vector3f c = new Vector3f((boxes[k] + boxes[k + 3]) / 2 - pivot[0], (boxes[k + 1] + boxes[k + 4]) / 2 - pivot[1], (boxes[k + 2] + boxes[k + 5]) / 2 - pivot[2]);
        Vector3f h = new Vector3f((boxes[k + 3] - boxes[k]) / 2, (boxes[k + 4] - boxes[k + 1]) / 2, (boxes[k + 5] - boxes[k + 2]) / 2);
        m.transform(c).add(pivot[0], pivot[1], pivot[2]);
        float[] out = new float[6];
        for (int i = 0; i < 3; i++) {
            float half = Math.abs(m.get(0, i)) * h.x + Math.abs(m.get(1, i)) * h.y + Math.abs(m.get(2, i)) * h.z;
            out[i] = c.get(i) - half;
            out[i + 3] = c.get(i) + half;
        }
        return out;
    }

    public List<Entity> touching(Predicate<String> names) {
        return touching(names, 0);
    }

    /**
     * Everybody who is touched by parts with these names right now, for attacks. Ask in every tick of a damage window and
     * remember who was hit. Entities that consist of parts are returned themselves, once.
     *
     * @param extra blocks by which every part reaches further than it looks
     */
    public List<Entity> touching(Predicate<String> names, double extra) {
        Set<Entity> out = new LinkedHashSet<>();
        for (HitboxPart p : parts()) {
            if (p.isPresent() && names.test(p.partName())) {
                for (Entity e : owner.level().getEntities(owner, p.getBoundingBox().inflate(extra), Entity::canBeHitByProjectile)) {
                    out.add(e instanceof PartEntity<?> part ? part.getParent() : e);
                }
            }
        }
        out.remove(owner);
        return List.copyOf(out);
    }

    /** Everything that is there, or null without hitboxes. */
    public @Nullable AABB bounds() {
        AABB all = null;
        for (HitboxPart p : parts()) {
            if (p.isPresent()) {
                all = all == null ? p.getBoundingBox() : all.minmax(p.getBoundingBox());
            }
        }
        return all;
    }
}
