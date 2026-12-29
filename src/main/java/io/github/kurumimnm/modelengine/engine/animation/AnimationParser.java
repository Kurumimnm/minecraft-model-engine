package io.github.kurumimnm.modelengine.engine.animation;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip.Channel;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip.Event;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip.Track;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Reads a clip (schemas/model_engine/v1/animation.schema.json) for one model. Unknown content is an error. */
public final class AnimationParser {
    public static final int SCHEMA_VERSION = 1;

    private AnimationParser() {
    }

    public static AnimationClip parse(String name, JsonElement root, ModelDefinition model) throws ModelFormatException {
        try {
            return read(name, root.getAsJsonObject(), model);
        } catch (IllegalStateException | ClassCastException | NumberFormatException | UnsupportedOperationException
                 | NullPointerException e) {
            throw new ModelFormatException("clip '" + name + "': missing value or wrong type: " + e.getMessage());
        }
    }

    private static AnimationClip read(String name, JsonObject o, ModelDefinition model) throws ModelFormatException {
        int version = o.get("schemaVersion").getAsInt();
        check(version == SCHEMA_VERSION, name, "schemaVersion " + version + " is not supported");
        float duration = o.get("duration").getAsFloat();
        check(duration > 0 && duration <= 3600, name, "duration must be above 0 and at most 3600 s");
        List<Track> tracks = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (JsonElement e : o.getAsJsonArray("tracks")) {
            JsonObject t = e.getAsJsonObject();
            String bone = t.get("bone").getAsString();
            int index = model.boneIndex(bone);
            check(index >= 0, name, "unknown bone '" + bone + "'");
            Channel channel = switch (t.get("channel").getAsString()) {
                case "translation" -> Channel.TRANSLATION;
                case "rotation" -> Channel.ROTATION;
                case "scale" -> Channel.SCALE;
                default -> throw new ModelFormatException("clip '" + name + "': unknown channel");
            };
            String where = bone + "." + channel.name().toLowerCase(Locale.ROOT);
            check(seen.add(where), name, where + " is defined twice");
            boolean step = switch (t.get("interpolation").getAsString()) {
                case "step" -> true;
                case "linear" -> false;
                // never guess: a curve played as straight lines looks almost right and is wrong
                default -> throw new ModelFormatException("clip '" + name + "', " + where
                        + ": only step and linear are played; the converter resamples cubic curves");
            };
            JsonArray times = t.getAsJsonArray("times");
            JsonArray values = t.getAsJsonArray("values");
            check(!times.isEmpty() && times.size() == values.size(), name, where + ": times and values differ in number");
            float[] ts = new float[times.size()];
            float[] vs = new float[ts.length * channel.size];
            for (int i = 0; i < ts.length; i++) {
                ts[i] = times.get(i).getAsFloat();
                check(ts[i] >= 0 && ts[i] <= duration + 1e-4f && (i == 0 || ts[i] > ts[i - 1]), name,
                        where + ": times must increase within the duration");
                JsonArray v = values.get(i).getAsJsonArray();
                check(v.size() == channel.size, name, where + ": a key needs " + channel.size + " numbers");
                float length = 0;
                for (int k = 0; k < channel.size; k++) {
                    float x = v.get(k).getAsFloat();
                    check(Float.isFinite(x), name, where + ": number is not finite");
                    vs[i * channel.size + k] = x;
                    length += x * x;
                }
                check(channel != Channel.ROTATION || Math.abs(length - 1) < 1e-3f, name,
                        where + ": rotation is not a unit quaternion");
            }
            tracks.add(new Track(index, channel, step, ts, vs));
        }
        List<Event> events = new ArrayList<>();
        for (JsonElement e : o.getAsJsonArray("events")) {
            float time = e.getAsJsonObject().get("time").getAsFloat();
            check(time >= 0 && time <= duration, name, "event outside the clip");
            events.add(new Event(time, e.getAsJsonObject().get("name").getAsString()));
        }
        events.sort(Comparator.comparingDouble(Event::time));
        return new AnimationClip(name, duration, o.get("loop").getAsBoolean(), tracks, events);
    }

    private static void check(boolean ok, String clip, String problem) throws ModelFormatException {
        if (!ok) {
            throw new ModelFormatException("clip '" + clip + "': " + problem);
        }
    }
}
