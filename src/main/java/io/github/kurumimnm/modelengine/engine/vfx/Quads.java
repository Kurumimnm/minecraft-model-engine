package io.github.kurumimnm.modelengine.engine.vfx;

import java.util.Arrays;
import org.jspecify.annotations.Nullable;

/** Growing list of quads that share how they are drawn. Positions are relative to the camera. */
public final class Quads {
    public record Look(boolean additive, @Nullable String texture) {
    }

    /** x, y, z, u, v for every vertex. */
    public float[] data = new float[20 * 32];
    public int[] colours = new int[4 * 32];
    public int vertices;

    void vertex(double x, double y, double z, float u, float v, int argb) {
        if (vertices == colours.length) {
            data = Arrays.copyOf(data, data.length * 2);
            colours = Arrays.copyOf(colours, colours.length * 2);
        }
        int i = vertices * 5;
        data[i] = (float) x;
        data[i + 1] = (float) y;
        data[i + 2] = (float) z;
        data[i + 3] = u;
        data[i + 4] = v;
        colours[vertices++] = argb;
    }
}
