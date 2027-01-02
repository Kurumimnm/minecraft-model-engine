package io.github.kurumimnm.modelengine.engine.hitbox;

import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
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
import net.minecraft.world.phys.AABB;
import net.neoforged.neoforge.entity.PartEntity;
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

    /** Goes by how the owner moves, like the renderer does with the same Locomotion. */
    public void tick(Locomotion locomotion, float scale) {
        double time = owner.tickCount / 20.0;
        float speed = (float) owner.position().subtract(owner.oldPosition()).horizontalDistance() * 20;
        String then = locomotion.next(steps, speed, Mth.wrapDegrees(owner.getYRot() - owner.yRotO) * 20);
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
        place(d, all, scale);
    }

    private void place(HitboxDefinition d, HitboxPart[] all, float scale) {
        // models look along -Z and entities along +Z, as in ModelEntityRenderer
        double angle = Math.toRadians(180 - owner.getViewYRot(1));
        double cos = Math.cos(angle);
        double sin = Math.sin(angle);
        for (int i = 0; i < all.length; i++) {
            int k = i * 6;
            if (i >= d.parts().size() || now[k + 3] - now[k] < GONE && now[k + 4] - now[k + 1] < GONE && now[k + 5] - now[k + 2] < GONE) {
                all[i].vanish();
                continue;
            }
            double x = (now[k] + now[k + 3]) / 2 * scale;
            double z = (now[k + 2] + now[k + 5]) / 2 * scale;
            double hx = (now[k + 3] - now[k]) / 2 * Math.abs(scale);
            double hz = (now[k + 5] - now[k + 2]) / 2 * Math.abs(scale);
            double y = Math.min(now[k + 1] * scale, now[k + 4] * scale);
            all[i].place(d.parts().get(i), owner.getX() + x * cos + z * sin, owner.getY() + y, owner.getZ() - x * sin + z * cos,
                    hx * Math.abs(cos) + hz * Math.abs(sin), (now[k + 4] - now[k + 1]) * Math.abs(scale), hx * Math.abs(sin) + hz * Math.abs(cos));
        }
    }

    /**
     * Everybody who is touched by parts with these names right now, for attacks. Ask in every tick of a damage window and
     * remember who was hit. Entities that consist of parts are returned themselves, once.
     */
    public List<Entity> touching(Predicate<String> names) {
        Set<Entity> out = new LinkedHashSet<>();
        for (HitboxPart p : parts()) {
            if (p.isPresent() && names.test(p.partName())) {
                for (Entity e : owner.level().getEntities(owner, p.getBoundingBox(), Entity::canBeHitByProjectile)) {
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
