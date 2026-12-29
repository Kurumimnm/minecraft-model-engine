package io.github.kurumimnm.modelengine.engine.animation;

import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;
import org.jspecify.annotations.Nullable;

/**
 * Plays clips of one object and blends from one to the next. All times are in seconds on a clock of the caller, such
 * as the age of an entity. {@link #apply} only reads the clock, so drawing twice or rarely changes nothing.
 *
 * <p>A new clip fades in on top of everything playing before it. Changing direction in the middle of a fade therefore
 * starts from exactly the pose that is on screen.
 */
public final class Animator {
    private static final class Entry {
        final AnimationClip clip;
        final double fadeStart;
        final float fade;
        /** Clip time {@code clipTime} was reached at clock time {@code clock}. */
        double clock;
        double clipTime;
        float speed;
        double eventsUntil;

        Entry(AnimationClip clip, double now, float fade, double clipTime, float speed) {
            this.clip = clip;
            fadeStart = now;
            this.fade = fade;
            clock = now;
            this.clipTime = clipTime;
            this.speed = speed;
            eventsUntil = clipTime;
        }

        double time(double now) {
            return clipTime + (now - clock) * speed;
        }

        float weight(double now) {
            if (fade <= 0) {
                return 1;
            }
            float t = (float) Math.clamp((now - fadeStart) / fade, 0, 1);
            return t * t * (3 - 2 * t);
        }
    }

    private final Map<String, AnimationClip> clips;
    private final List<Entry> entries = new ArrayList<>();
    private final Pose scratch;

    public Animator(ModelDefinition model, Map<String, AnimationClip> clips) {
        this.clips = clips;
        scratch = new Pose(model);
    }

    public @Nullable String current() {
        return entries.isEmpty() ? null : entries.getLast().clip.name();
    }

    /** Clip time of the current clip. */
    public double time(double now) {
        return entries.isEmpty() ? 0 : entries.getLast().time(now);
    }

    /** True once a clip that does not loop has reached its end. */
    public boolean finished(double now) {
        return !entries.isEmpty() && !entries.getLast().clip.loop() && time(now) >= entries.getLast().clip.duration();
    }

    /** Like {@link #start}, but leaves the clip alone when it is already the current one. */
    public boolean play(String clip, double now, float fade) {
        return clip.equals(current()) || start(clip, now, fade, 0, 1);
    }

    /**
     * Starts a clip, even if it is playing already.
     *
     * @param fade     seconds until only this clip is visible
     * @param clipTime where in the clip to begin, for example to join something that began earlier
     * @return false when the model has no such clip; what was playing goes on
     */
    public boolean start(String clip, double now, float fade, double clipTime, float speed) {
        AnimationClip c = clips.get(clip);
        if (c == null) {
            return false;
        }
        prune(now);
        entries.add(new Entry(c, now, entries.isEmpty() ? 0 : fade, clipTime, speed));
        return true;
    }

    /** Changes the speed of the current clip without a jump. */
    public void setSpeed(double now, float speed) {
        if (!entries.isEmpty() && entries.getLast().speed != speed) {
            Entry e = entries.getLast();
            e.clipTime = e.time(now);
            e.clock = now;
            e.speed = speed;
        }
    }

    public void stop() {
        entries.clear();
    }

    /** Writes local transforms on top of the rest pose. The caller updates the matrices. */
    public void apply(double now, Pose pose) {
        prune(now);
        for (int n = 0; n < entries.size(); n++) {
            Entry e = entries.get(n);
            float w = n == 0 ? 1 : e.weight(now);
            if (w >= 1) {
                pose.reset();
                e.clip.sample(e.time(now), pose);
            } else if (w > 0) {
                scratch.reset();
                e.clip.sample(e.time(now), scratch);
                blend(pose, scratch, w);
            }
        }
    }

    /** Moves {@code pose} towards {@code to} by weight 0 to 1. */
    public static void blend(Pose pose, Pose to, float weight) {
        for (int i = 0; i < pose.rotation.length; i++) {
            pose.translation[i].lerp(to.translation[i], weight);
            pose.rotation[i].slerp(to.rotation[i], weight).normalize();
            pose.scale[i].lerp(to.scale[i], weight);
        }
    }

    /**
     * Reports events of the current clip since the last call. Clips that are fading out stay silent, so an
     * interrupted action does not fire later. Backwards playback reports nothing.
     */
    public void pollEvents(double now, Consumer<AnimationClip.Event> out) {
        if (entries.isEmpty()) {
            return;
        }
        Entry e = entries.getLast();
        double t = e.time(now);
        if (t > e.eventsUntil) {
            double from = e.eventsUntil;
            e.eventsUntil = t;          // first, so a listener that starts another clip cannot make it repeat
            e.clip.events(from, t, out);
        }
    }

    int layers() {
        return entries.size();
    }

    /** Everything below a clip that has fully faded in is invisible. */
    private void prune(double now) {
        for (int n = entries.size() - 1; n > 0; n--) {
            if (entries.get(n).weight(now) >= 1) {
                entries.subList(0, n).clear();
                return;
            }
        }
    }
}
