package io.github.kurumimnm.modelengine.engine.hitbox;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import io.github.kurumimnm.modelengine.engine.model.Fields;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.jspecify.annotations.Nullable;

/**
 * Where the parts of one model are, at rest and during its clips, worked out when the model was made. A server needs
 * no skeleton for it. A box is six numbers in model space: lowest x, y, z and highest x, y, z.
 *
 * @param width  of the box that collides with blocks
 * @param height of the same
 */
public record HitboxDefinition(float width, float height, List<String> parts, float[] rest, Map<String, Clip> clips) {
    public static final int MAX_PARTS = 24;
    private static final int MAX_FRAMES = 1200;
    private static final float LIMIT = 1024;

    /** Frames lie {@code duration / (frames - 1)} apart; the last one is the end. */
    public record Clip(float duration, boolean loop, float[][] frames) {
        void sample(double time, float[] out) {
            double t = loop ? time - Math.floor(time / duration) * duration : Math.clamp(time, 0, duration);
            double at = t / duration * (frames.length - 1);
            int i = Math.clamp((int) at, 0, Math.max(frames.length - 2, 0));
            blend(frames[i], frames[Math.min(i + 1, frames.length - 1)], (float) Math.clamp(at - i, 0, 1), out);
        }
    }

    /** The boxes at a moment; those at rest when there is no such clip. */
    public void sample(@Nullable String clip, double time, float[] out) {
        Clip c = clip == null ? null : clips.get(clip);
        if (c == null) {
            System.arraycopy(rest, 0, out, 0, rest.length);
        } else {
            c.sample(time, out);
        }
    }

    static void blend(float[] a, float[] b, float weight, float[] out) {
        for (int i = 0; i < a.length; i++) {
            out[i] = a[i] + (b[i] - a[i]) * weight;
        }
    }

    public static HitboxDefinition parse(String name, JsonElement json) throws ModelFormatException {
        Fields f = new Fields(json, name);
        if (f.whole("schemaVersion", 0, 1 << 20) != 1) {
            throw f.error("schemaVersion", "only 1 is known");
        }
        f.text("model", "");
        float[] size = f.vector("size", new float[] {0, 0}, LIMIT);
        if (!(size[0] > 0 && size[1] > 0)) {
            throw f.error("size", "width and height are needed");
        }
        Set<String> parts = new LinkedHashSet<>();
        for (JsonElement e : f.array("parts")) {
            if (!e.isJsonPrimitive() || !parts.add(e.getAsString())) {
                throw f.error("parts", "different names are needed");
            }
        }
        if (parts.isEmpty() || parts.size() > MAX_PARTS) {
            throw f.error("parts", "1 to " + MAX_PARTS + " are possible");
        }
        float[] rest = boxes(f.get("rest"), f.where("rest"), parts.size());
        Map<String, Clip> clips = new LinkedHashMap<>();
        JsonElement all = f.get("clips");
        if (!all.isJsonObject()) {
            throw f.error("clips", "an object is needed");
        }
        for (Map.Entry<String, JsonElement> e : all.getAsJsonObject().entrySet()) {
            Fields c = new Fields(e.getValue(), f.where("clips") + "." + e.getKey());
            float duration = c.number("duration", 1e-3f, 3600);
            boolean loop = c.flag("loop", false);
            JsonArray a = c.array("frames");
            if (a.isEmpty() || a.size() > MAX_FRAMES) {
                throw c.error("frames", "1 to " + MAX_FRAMES + " are possible");
            }
            float[][] frames = new float[a.size()][];
            for (int i = 0; i < frames.length; i++) {
                frames[i] = boxes(a.get(i), c.where("frames") + "[" + i + "]", parts.size());
            }
            c.finish();
            clips.put(e.getKey(), new Clip(duration, loop, frames));
        }
        f.finish();
        return new HitboxDefinition(size[0], size[1], List.copyOf(parts), rest, Map.copyOf(clips));
    }

    private static float[] boxes(JsonElement e, String where, int parts) throws ModelFormatException {
        if (!e.isJsonArray() || e.getAsJsonArray().size() != parts * 6) {
            throw new ModelFormatException(where + ": six numbers for each part are needed");
        }
        float[] out = new float[parts * 6];
        for (int i = 0; i < out.length; i++) {
            out[i] = Fields.number(e.getAsJsonArray().get(i), where, -LIMIT, LIMIT);
        }
        for (int i = 0; i < out.length; i++) {
            if (i % 6 < 3 && out[i] > out[i + 3]) {
                throw new ModelFormatException(where + ": a box ends before it begins");
            }
        }
        return out;
    }
}
