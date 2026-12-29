package io.github.kurumimnm.modelengine.engine.vfx;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import io.github.kurumimnm.modelengine.engine.model.Fields;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;

/**
 * A value over a life from 0 to 1. In json a constant, a list of {@code [time, value]} keys, or
 * {@code {"keys": [...], "ease": "linear" | "smooth" | "step"}}. Colours are {@code #RRGGBB} or {@code #RRGGBBAA}.
 */
public final class Curve {
    private final float[] times;
    private final float[] values;
    private final int size;
    private final String ease;

    private Curve(float[] times, float[] values, int size, String ease) {
        this.times = times;
        this.values = values;
        this.size = size;
        this.ease = ease;
    }

    public static Curve constant(float... value) {
        return new Curve(new float[] {0}, value, value.length, "linear");
    }

    static Curve number(Fields f, String name, float otherwise, float min, float max) throws ModelFormatException {
        return f.has(name) ? parse(f.get(name), f.where(name), false, min, max) : constant(otherwise);
    }

    static Curve colour(Fields f, String name) throws ModelFormatException {
        return f.has(name) ? parse(f.get(name), f.where(name), true, 0, 0) : constant(1, 1, 1, 1);
    }

    private static Curve parse(JsonElement e, String where, boolean colour, float min, float max) throws ModelFormatException {
        String ease = "linear";
        if (e.isJsonObject()) {
            Fields f = new Fields(e, where);
            ease = f.word("ease", "linear", "smooth", "step");
            e = f.array("keys");
            f.finish();
        }
        int size = colour ? 4 : 1;
        if (!e.isJsonArray()) {
            return constant(value(e, where, colour, min, max));
        }
        JsonArray keys = e.getAsJsonArray();
        if (keys.isEmpty()) {
            throw new ModelFormatException(where + ": at least one key is needed");
        }
        float[] times = new float[keys.size()];
        float[] values = new float[times.length * size];
        for (int i = 0; i < times.length; i++) {
            if (!keys.get(i).isJsonArray() || keys.get(i).getAsJsonArray().size() != 2) {
                throw new ModelFormatException(where + ": a key is [time, value]");
            }
            JsonArray k = keys.get(i).getAsJsonArray();
            times[i] = Fields.number(k.get(0), where, 0, 1);
            if (i > 0 && times[i] <= times[i - 1]) {
                throw new ModelFormatException(where + ": times must increase");
            }
            System.arraycopy(value(k.get(1), where, colour, min, max), 0, values, i * size, size);
        }
        return new Curve(times, values, size, ease);
    }

    private static float[] value(JsonElement e, String where, boolean colour, float min, float max) throws ModelFormatException {
        if (!colour) {
            return new float[] {Fields.number(e, where, min, max)};
        }
        String s = e.isJsonPrimitive() ? e.getAsString() : "";
        if (!s.matches("#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})")) {
            throw new ModelFormatException(where + ": a colour is #RRGGBB or #RRGGBBAA");
        }
        float[] out = {0, 0, 0, 1};
        for (int i = 0; i < s.length() / 2; i++) {
            out[i] = Integer.parseInt(s.substring(1 + 2 * i, 3 + 2 * i), 16) / 255f;
        }
        return out;
    }

    public float at(float t) {
        return at(t, 0);
    }

    private float at(float t, int channel) {
        int n = times.length;
        if (!(t > times[0])) {
            return values[channel];
        }
        if (t >= times[n - 1]) {
            return values[(n - 1) * size + channel];
        }
        int i = 0;
        while (t >= times[i + 1]) {
            i++;
        }
        float s = (t - times[i]) / (times[i + 1] - times[i]);
        s = switch (ease) {
            case "step" -> 0;
            case "smooth" -> s * s * (3 - 2 * s);
            default -> s;
        };
        float a = values[i * size + channel];
        return a + (values[(i + 1) * size + channel] - a) * s;
    }

    /** ARGB, with the alpha multiplied by {@code alpha} and the colour by {@code shade}. */
    public int colour(float t, float alpha, float shade) {
        return byteOf(at(t, 3) * alpha) << 24 | byteOf(at(t, 0) * shade) << 16 | byteOf(at(t, 1) * shade) << 8
                | byteOf(at(t, 2) * shade);
    }

    private static int byteOf(float v) {
        return Math.round(Math.clamp(v, 0f, 1f) * 255);
    }

    float max() {
        float m = 0;
        for (float v : values) {
            m = Math.max(m, v);
        }
        return m;
    }
}
