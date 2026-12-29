package io.github.kurumimnm.modelengine.client.engine.render;

/**
 * What the engine itself costs, for profiling. Off unless somebody asks, and then only a few additions per model.
 * Render thread only.
 */
public final class RenderStats {
    public enum Phase {
        /** Bone matrices, animation and culling. */
        POSE,
        /** Copying the state of a frame and deforming meshes. */
        EXTRACT,
        /** Writing vertices into Minecraft's buffers. */
        EMIT,
        /** Working out effects. */
        EFFECTS
    }

    private static boolean enabled;
    private static final long[] NANOS = new long[Phase.values().length];
    private static long vertices;
    private static long models;
    private static long submits;

    private RenderStats() {
    }

    /** Starts counting from zero, or stops. */
    public static void enable(boolean on) {
        enabled = on;
        java.util.Arrays.fill(NANOS, 0);
        vertices = models = submits = 0;
    }

    /** To be passed to {@link #end}. */
    public static long begin() {
        return enabled ? System.nanoTime() : 0;
    }

    public static void end(Phase phase, long begin) {
        if (enabled) {
            NANOS[phase.ordinal()] += System.nanoTime() - begin;
        }
    }

    public static void count(int newModels, int newSubmits, int newVertices) {
        if (enabled) {
            models += newModels;
            submits += newSubmits;
            vertices += newVertices;
        }
    }

    /** Averages over a number of frames. Submits are packets handed to Minecraft, which merges them into fewer draws. */
    public static String report(int frames) {
        StringBuilder s = new StringBuilder();
        for (Phase p : Phase.values()) {
            s.append(String.format(java.util.Locale.ROOT, "%s %.3f ms, ", p.name().toLowerCase(java.util.Locale.ROOT),
                    NANOS[p.ordinal()] / 1e6 / frames));
        }
        return s + String.format(java.util.Locale.ROOT, "models %d, submits %d, vertices %d", models / frames, submits / frames,
                vertices / frames);
    }
}
