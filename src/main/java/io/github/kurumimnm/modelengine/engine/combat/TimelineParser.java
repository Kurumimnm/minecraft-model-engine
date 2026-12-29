package io.github.kurumimnm.modelengine.engine.combat;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Place;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Type;
import io.github.kurumimnm.modelengine.engine.model.Fields;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Reads schemas/model_engine/v1/timeline.schema.json. */
public final class TimelineParser {
    public static final int SCHEMA_VERSION = 1;
    private static final int LONGEST = 20 * 600;

    private TimelineParser() {
    }

    public static TimelineDefinition parse(String id, JsonElement root) throws ModelFormatException {
        Fields f = new Fields(root, "timeline");
        int version = f.whole("schemaVersion", 0, 1000);
        if (version != SCHEMA_VERSION) {
            throw f.error("schemaVersion", version + " is not supported");
        }
        f.text("id", id);
        int duration = f.whole("durationTicks", 1, LONGEST);
        JsonArray list = f.array("events");
        f.finish();
        if (list.size() > 256) {
            throw f.error("events", "more than 256");
        }
        List<Event> events = new ArrayList<>();
        for (int i = 0; i < list.size(); i++) {
            Fields e = new Fields(list.get(i), "events[" + i + "]");
            events.add(event(e, duration));
            e.finish();
        }
        TimelineDefinition d = new TimelineDefinition(id, duration, events);
        // a window that never closes would hurt for ever
        Set<String> open = new HashSet<>();
        for (Event e : d.events()) {
            if (e.type() == Type.DAMAGE_WINDOW_START && !open.add(e.name())) {
                throw f.error("events", "damage window '" + e.name() + "' starts twice");
            }
            if (e.type() == Type.DAMAGE_WINDOW_END && !open.remove(e.name())) {
                throw f.error("events", "damage window '" + e.name() + "' ends without a start");
            }
        }
        if (!open.isEmpty()) {
            throw f.error("events", "damage windows without an end: " + open);
        }
        return d;
    }

    private static Event event(Fields f, int duration) throws ModelFormatException {
        int tick = f.whole("tick", 0, duration);
        String type = f.text("type");
        return switch (type) {
            case "animation" -> new Event(tick, Type.ANIMATION, f.text("clip"), null, Place.FOLLOW, 0);
            case "vfx" -> {
                Place place = switch (f.word("place", "follow", "self", "target")) {
                    case "self" -> Place.SELF;
                    case "target" -> Place.TARGET;
                    default -> Place.FOLLOW;
                };
                String effect = f.text("effect");
                if (!effect.matches("[a-z0-9_.-]+:[a-z0-9_./-]+")) {
                    throw f.error("effect", "'" + effect + "' is not namespace:path");
                }
                if (place == Place.FOLLOW) {
                    yield new Event(tick, Type.VFX, effect, f.text("socket", null), place, 0);
                }
                yield new Event(tick, Type.VFX, effect, null, place, f.whole("durationTicks", 1, LONGEST));
            }
            case "damage_window_start" -> new Event(tick, Type.DAMAGE_WINDOW_START, f.text("name", "main"), null, Place.FOLLOW, 0);
            case "damage_window_end" -> new Event(tick, Type.DAMAGE_WINDOW_END, f.text("name", "main"), null, Place.FOLLOW, 0);
            case "marker" -> new Event(tick, Type.MARKER, f.text("name"), null, Place.FOLLOW, 0);
            default -> throw f.error("type", "'" + type + "' is not known");
        };
    }
}
