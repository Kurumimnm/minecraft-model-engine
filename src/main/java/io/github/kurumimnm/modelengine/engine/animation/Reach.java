package io.github.kurumimnm.modelengine.engine.animation;

import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import org.joml.Matrix4f;
import org.joml.Quaternionf;
import org.joml.Vector3f;

/**
 * Changes a finished pose so that it fits its surroundings: a neck that turns towards something, and feet that stand on
 * the ground below them. Everything is in model space, and the matrices are up to date before and after.
 */
public final class Reach {
    private Reach() {
    }

    /**
     * Turns a chain of bones, first to last, each a little more than the one before it.
     *
     * @param yaw   degrees to the right of the model, as the game counts
     * @param pitch degrees downwards
     */
    public static void look(Pose pose, int[] bones, float yaw, float pitch) {
        if (bones.length == 0 || Math.abs(yaw) + Math.abs(pitch) < 1e-3f) {
            return;
        }
        Quaternionf before = new Quaternionf();
        for (int k = 0; k < bones.length; k++) {
            float share = (k + 1f) / bones.length;
            // the model looks along -Z, so right and down are both negative turns
            Quaternionf all = new Quaternionf().rotationY((float) Math.toRadians(-yaw * share)).rotateX((float) Math.toRadians(-pitch * share));
            turn(pose, bones[k], before, all);
            before = all;
        }
        pose.update();
    }

    /** Gives a bone {@code own} on top of its turn in model space, when its parent has already got {@code parent}. Reads the old matrices. */
    private static void turn(Pose pose, int bone, Quaternionf parent, Quaternionf own) {
        int p = pose.model().bones().get(bone).parent();
        Quaternionf w = p < 0 ? new Quaternionf() : pose.matrix(p).getNormalizedRotation(new Quaternionf());
        // (parent * w)^-1 * own * w * local
        Quaternionf q = new Quaternionf(parent).mul(w).conjugate().mul(own).mul(w);
        pose.rotation[bone].set(q.mul(pose.rotation[bone])).normalize();
    }

    /** One leg of two parts, with or without a foot that keeps its direction. */
    public static final class Leg {
        private final int upper;
        private final int lower;
        private final int foot;
        private final Vector3f tip;
        /** From the hip to the ground at rest. */
        public final float length;

        /** @param foot -1 for none. @param tip where it touches the ground at rest */
        public Leg(ModelDefinition model, int upper, int lower, int foot, float[] tip) {
            this.upper = upper;
            this.lower = lower;
            this.foot = foot;
            Pose rest = new Pose(model);
            this.tip = rest.matrix(carrier()).invert(new Matrix4f()).transformPosition(new Vector3f(tip));
            length = rest.matrix(upper).getTranslation(new Vector3f()).distance(tip[0], tip[1], tip[2]);
        }

        private int carrier() {
            return foot >= 0 ? foot : lower;
        }

        /** Where it touches the ground now. */
        public Vector3f tip(Pose pose) {
            return pose.matrix(carrier()).transformPosition(tip, new Vector3f());
        }

        /** Bends the knee so that the foot is this much higher, or lower as far as the leg is long. */
        public void lift(Pose pose, float height) {
            if (Math.abs(height) < 1e-4f) {
                return;
            }
            Vector3f hip = pose.matrix(upper).getTranslation(new Vector3f());
            Vector3f thigh = pose.matrix(lower).getTranslation(new Vector3f()).sub(hip);
            Vector3f ankle = foot >= 0 ? pose.matrix(foot).getTranslation(new Vector3f()) : tip(pose);
            Vector3f shin = new Vector3f(ankle).sub(hip).sub(thigh);
            Vector3f to = ankle.add(0, height, 0, new Vector3f()).sub(hip);
            float a = thigh.length();
            float b = shin.length();
            float far = to.length();
            if (a < 1e-5f || b < 1e-5f || far < 1e-5f) {
                return;
            }
            Vector3f along = to.div(far, new Vector3f());
            far = Math.clamp(far, Math.abs(a - b) + 1e-4f * a, (a + b) * 0.9999f);
            // the knee stays on the side it is on; a straight leg bends forwards
            Vector3f side = new Vector3f(thigh).sub(new Vector3f(along).mul(thigh.dot(along)));
            if (side.length() < 0.01f * a) {
                side.set(0, 0, -1).sub(new Vector3f(along).mul(-along.z));
                if (side.length() < 1e-3f) {
                    side.set(0, 1, 0);
                }
            }
            side.normalize();
            float down = (a * a - b * b + far * far) / (2 * far);
            Vector3f knee = new Vector3f(along).mul(down).add(side.mul((float) Math.sqrt(Math.max(0, a * a - down * down))));
            Quaternionf first = new Quaternionf().rotationTo(thigh, knee);
            Quaternionf second = new Quaternionf().rotationTo(shin, along.mul(far).sub(knee));
            turn(pose, upper, new Quaternionf(), first);
            turn(pose, lower, first, second);
            if (foot >= 0) {
                turn(pose, foot, second, new Quaternionf());
            }
            pose.update();
        }
    }
}
