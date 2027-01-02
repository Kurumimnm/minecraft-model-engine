package io.github.kurumimnm.modelengine.engine.sound;

import com.google.gson.JsonElement;
import io.github.kurumimnm.modelengine.engine.model.Fields;
import io.github.kurumimnm.modelengine.engine.model.ModelFiles;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.minecraft.resources.Identifier;
import net.minecraft.sounds.SoundEvent;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.level.Level;
import org.jspecify.annotations.Nullable;

/**
 * What a model sounds like: which sound belongs to which moment of a clip, and the voice of a mob. The sounds themselves
 * are ordinary ones of the game, in {@code sounds.json}.
 */
public record ModelSounds(Map<String, List<Cue>> clips, Map<String, SoundEvent> voice) {
    /** One sound in a clip. @param time seconds after its start */
    public record Cue(float time, SoundEvent sound, float volume, float pitch) {
    }

    public static final ModelFiles<ModelSounds> SERVER = new ModelFiles<>("sounds", "sounds (server)", ModelSounds::parse);
    public static final ModelFiles<ModelSounds> CLIENT = new ModelFiles<>("sounds", "sounds (client)", ModelSounds::parse);

    public static @Nullable ModelSounds get(Level level, @Nullable Identifier model) {
        return (level.isClientSide() ? CLIENT : SERVER).get(model);
    }

    /** One of ambient, hurt or death, or null. */
    public static @Nullable SoundEvent voice(Level level, @Nullable Identifier model, String kind) {
        ModelSounds s = get(level, model);
        return s == null ? null : s.voice.get(kind);
    }

    public static ModelSounds parse(String name, JsonElement json) throws ModelFormatException {
        Fields f = new Fields(json, name);
        if (f.whole("schemaVersion", 0, 1 << 20) != 1) {
            throw f.error("schemaVersion", "only 1 is known");
        }
        Map<String, List<Cue>> clips = new LinkedHashMap<>();
        for (Map.Entry<String, JsonElement> e : object(f, "clips").entrySet()) {
            List<Cue> cues = new ArrayList<>();
            if (!e.getValue().isJsonArray()) {
                throw f.error("clips", "lists are needed");
            }
            for (JsonElement x : e.getValue().getAsJsonArray()) {
                Fields c = new Fields(x, f.where("clips") + "." + e.getKey());
                cues.add(new Cue(c.number("time", 0, 3600), sound(c, c.text("sound"), 0), c.number("volume", 1, 0, 16), c.number("pitch", 1, 0.1f, 4)));
                c.finish();
            }
            clips.put(e.getKey(), List.copyOf(cues));
        }
        Map<String, SoundEvent> voice = new LinkedHashMap<>();
        for (Map.Entry<String, JsonElement> e : object(f, "voice").entrySet()) {
            Fields v = new Fields(e.getValue(), f.where("voice") + "." + e.getKey());
            voice.put(e.getKey(), sound(v, v.text("sound"), v.number("range", 16, 1, 512)));
            v.finish();
        }
        f.finish();
        return new ModelSounds(Map.copyOf(clips), Map.copyOf(voice));
    }

    private static Map<String, JsonElement> object(Fields f, String name) throws ModelFormatException {
        JsonElement e = f.get(name);
        if (!e.isJsonObject()) {
            throw f.error(name, "an object is needed");
        }
        return e.getAsJsonObject().asMap();
    }

    private static SoundEvent sound(Fields f, String id, float range) throws ModelFormatException {
        Identifier i = Identifier.tryParse(id);
        if (i == null) {
            throw f.error("sound", "'" + id + "' is not a name");
        }
        return range > 0 ? SoundEvent.createFixedRangeEvent(i, range) : SoundEvent.createVariableRangeEvent(i);
    }

    /** Which cues lie in the time from {@code from} (left out) to {@code to}; a loop comes by again. */
    public static List<Cue> between(List<Cue> cues, double from, double to, double duration, boolean loop) {
        List<Cue> out = new ArrayList<>();
        for (Cue c : cues) {
            if (loop ? Math.floor((to - c.time) / duration) > Math.floor((from - c.time) / duration) && to >= c.time : c.time > from && c.time <= to) {
                out.add(c);
            }
        }
        return out;
    }

    /** Remembers how far one entity has got, and lets the client hear what comes by. */
    public static final class Ear {
        private @Nullable String clip;
        private double last;

        public void tick(Entity owner, @Nullable Identifier model, @Nullable String clip, double seconds, double duration, boolean loop) {
            ModelSounds s = clip == null ? null : get(owner.level(), model);
            boolean again = clip != null && clip.equals(this.clip) && seconds >= last;
            double from = again && seconds - last < 1 ? last : seconds < 0.3 ? -1e-6 : seconds;
            this.clip = clip;
            last = seconds;
            if (s != null && !owner.isSilent()) {
                for (Cue c : between(s.clips.getOrDefault(clip, List.of()), from, seconds, duration, loop)) {
                    owner.level().playLocalSound(owner, c.sound, owner.getSoundSource(), c.volume, c.pitch);
                }
            }
        }
    }
}
