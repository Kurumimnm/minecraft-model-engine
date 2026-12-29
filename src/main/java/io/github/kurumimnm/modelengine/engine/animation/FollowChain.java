package io.github.kurumimnm.modelengine.engine.animation;

import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import org.joml.Quaternionf;
import org.joml.Quaternionfc;

/**
 * A chain of bones that trails behind: every link looks where it would have looked a moment ago, later links longer
 * ago. Only rotations change, so links never come apart. Belongs to one object and remembers its recent past.
 */
public final class FollowChain {
    private static final int SIZE = 128;
    private static final double SPACING = 1 / 100.0;
    /** After a gap this long, such as an object that was not drawn, the past says nothing about the present. */
    private static final double FORGET = 0.5;

    private final ModelDefinition model;
    private final int[] links;
    private final float delay;
    private final float strength;
    private final float limit;
    private final double[] times = new double[SIZE];
    private final Quaternionf[][] past;
    private int count;
    private final Quaternionf[] world;

    /**
     * @param links    bones from the base to the tip, each a descendant of the one before
     * @param delay    seconds per link; all links together must stay below about a second
     * @param strength 0 stiff, 1 full delay
     * @param limit    most a link may lag behind, in radians
     */
    public FollowChain(ModelDefinition model, int[] links, float delay, float strength, float limit) {
        if (links.length == 0 || delay < 0 || delay * links.length > SIZE * SPACING * 0.9) {
            throw new IllegalArgumentException("a chain needs links and at most " + SIZE * SPACING * 0.9 + " s of delay");
        }
        for (int i = 0; i < links.length; i++) {
            if (links[i] < 0 || links[i] >= model.bones().size() || i > 0 && !below(model, links[i], links[i - 1])) {
                throw new IllegalArgumentException("chain links must exist and follow each other");
            }
        }
        this.model = model;
        this.links = links.clone();
        this.delay = delay;
        this.strength = strength;
        this.limit = limit;
        past = new Quaternionf[SIZE][links.length];
        for (Quaternionf[] row : past) {
            for (int i = 0; i < row.length; i++) {
                row[i] = new Quaternionf();
            }
        }
        world = new Quaternionf[model.bones().size()];
        for (int i = 0; i < world.length; i++) {
            world[i] = new Quaternionf();
        }
    }

    private static boolean below(ModelDefinition model, int bone, int ancestor) {
        while (bone > ancestor) {
            bone = model.bones().get(bone).parent();
        }
        return bone == ancestor;
    }

    /**
     * Bends the chain after all other motion was applied.
     *
     * @param root how the whole object is turned in the world, so that turning on the spot swings the chain
     */
    public void apply(double now, Quaternionfc root, Pose pose) {
        turn(root, pose);
        remember(now);
        Quaternionf target = new Quaternionf();
        Quaternionf parent = new Quaternionf();
        for (int i = 0; i < links.length; i++) {
            int b = links[i];
            target.set(world[b]);
            lookup(now - delay * (i + 1), i, parent);
            float cos = Math.min(Math.abs(target.dot(parent)), 1);
            float angle = 2 * (float) Math.acos(cos) * strength;
            float s = angle > limit ? strength * limit / angle : strength;
            target.slerp(parent, s).normalize();
            // earlier links have moved, so the parent has to be worked out again
            turnParent(root, pose, model.bones().get(b).parent(), parent);
            pose.rotation[b].set(parent.invert()).mul(target).normalize();
        }
    }

    private void turn(Quaternionfc root, Pose pose) {
        for (int i = 0; i < world.length; i++) {
            int p = model.bones().get(i).parent();
            world[i].set(p < 0 ? root : world[p]).mul(pose.rotation[i]);
        }
    }

    private void turnParent(Quaternionfc root, Pose pose, int bone, Quaternionf out) {
        out.identity();
        for (int b = bone; b >= 0; b = model.bones().get(b).parent()) {
            out.premul(pose.rotation[b]);
        }
        out.premul(root);
    }

    private void remember(double now) {
        if (count > 0 && (now < times[0] || now - times[0] > FORGET)) {
            count = 0;
        }
        // the newest entry is replaced until it is far enough from the one before, which keeps the past long enough
        if (count < 2 && !(count == 1 && now == times[0]) || count >= 2 && times[0] - times[1] >= SPACING) {
            Quaternionf[] last = past[SIZE - 1];
            System.arraycopy(past, 0, past, 1, SIZE - 1);
            System.arraycopy(times, 0, times, 1, SIZE - 1);
            past[0] = last;
            count = Math.min(count + 1, SIZE);
        }
        times[0] = now;
        for (int i = 0; i < links.length; i++) {
            past[0][i].set(world[links[i]]);
        }
    }

    private void lookup(double time, int link, Quaternionf out) {
        for (int k = 0; k < count - 1; k++) {
            if (times[k + 1] <= time) {
                double span = times[k] - times[k + 1];
                float s = span > 0 ? (float) ((time - times[k + 1]) / span) : 1;
                past[k + 1][link].slerp(past[k][link], Math.clamp(s, 0, 1), out);
                return;
            }
        }
        out.set(past[count - 1][link]);
    }
}
