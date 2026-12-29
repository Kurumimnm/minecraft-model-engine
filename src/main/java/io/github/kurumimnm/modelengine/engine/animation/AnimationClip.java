package io.github.kurumimnm.modelengine.engine.animation;

import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.util.Arrays;
import java.util.List;
import java.util.function.Consumer;
import org.joml.Quaternionf;
import org.joml.Vector3f;

/**
 * Immutable motion of one model: absolute local transforms over time. Bones without a track keep whatever the pose
 * already holds, normally the rest pose.
 */
public record AnimationClip(String name, float duration, boolean loop, List<Track> tracks, List<Event> events) {
    public enum Channel {
        TRANSLATION(3), ROTATION(4), SCALE(3);

        public final int size;

        Channel(int size) {
            this.size = size;
        }
    }

    /** {@code values} holds the keys one after the other. With {@code step} a key holds until the next one. */
    public record Track(int bone, Channel channel, boolean step, float[] times, float[] values) {
    }

    /** Something that happens at a moment, for effects and tests. Never decides damage by itself. */
    public record Event(float time, String name) {
    }

    public AnimationClip {
        tracks = List.copyOf(tracks);
        events = List.copyOf(events);
    }

    /** Position inside the clip for a play time that may run on forever. */
    public float local(double time) {
        if (loop) {
            double t = time % duration;
            return (float) (t < 0 ? t + duration : t);
        }
        return (float) Math.clamp(time, 0, duration);
    }

    public void sample(double time, Pose pose) {
        sample(time, 1, pose);
    }

    /** Moves the pose towards this clip; at weight 1 it is the clip, for the channels that have tracks. */
    public void sample(double time, float weight, Pose pose) {
        float t = local(time);
        Quaternionf value = new Quaternionf();
        Quaternionf other = new Quaternionf();
        for (Track k : tracks) {
            int n = k.times.length;
            int i = Arrays.binarySearch(k.times, t);
            i = i >= 0 ? i : -i - 2;
            float s = 0;
            if (i < 0) {
                i = 0;
            } else if (i >= n - 1) {
                i = n - 1;
            } else if (!k.step) {
                s = (t - k.times[i]) / (k.times[i + 1] - k.times[i]);
            }
            int a = i * k.channel.size;
            int b = s > 0 ? a + k.channel.size : a;
            float[] v = k.values;
            switch (k.channel) {
                // JOML's slerp goes the shorter way round
                case ROTATION -> {
                    value.set(v[a], v[a + 1], v[a + 2], v[a + 3]).slerp(other.set(v[b], v[b + 1], v[b + 2], v[b + 3]), s);
                    Quaternionf out = pose.rotation[k.bone];
                    (weight >= 1 ? out.set(value) : out.slerp(value, weight)).normalize();
                }
                case TRANSLATION -> toward(pose.translation[k.bone], v, a, b, s, weight);
                case SCALE -> toward(pose.scale[k.bone], v, a, b, s, weight);
            }
        }
    }

    private static void toward(Vector3f out, float[] v, int a, int b, float s, float weight) {
        float x = v[a] + (v[b] - v[a]) * s;
        float y = v[a + 1] + (v[b + 1] - v[a + 1]) * s;
        float z = v[a + 2] + (v[b + 2] - v[a + 2]) * s;
        if (weight >= 1) {
            out.set(x, y, z);
        } else {
            out.add((x - out.x) * weight, (y - out.y) * weight, (z - out.z) * weight);
        }
    }

    /**
     * Reports the events in {@code from <= time < to}, once per pass of a loop. Calling it with adjoining ranges
     * reports every event exactly once. The end of a clip that does not loop counts when it is reached.
     */
    public void events(double from, double to, Consumer<Event> out) {
        if (events.isEmpty() || !(to > from)) {
            return;
        }
        if (!loop) {
            for (Event e : events) {
                boolean last = e.time >= duration;
                if (last ? from < duration && to >= duration : e.time >= from && e.time < to) {
                    out.accept(e);
                }
            }
            return;
        }
        // after a long pause only the newest pass is worth reporting
        long first = (long) Math.floor(Math.max(from, to - duration) / duration);
        double start = Math.max(from, to - duration);
        for (long pass = first; pass * (double) duration < to; pass++) {
            for (Event e : events) {
                double at = pass * (double) duration + e.time;
                if (at >= start && at < to) {
                    out.accept(e);
                }
            }
        }
    }
}
