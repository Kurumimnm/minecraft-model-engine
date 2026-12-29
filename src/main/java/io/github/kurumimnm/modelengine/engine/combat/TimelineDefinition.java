package io.github.kurumimnm.modelengine.engine.combat;

import java.util.Comparator;
import java.util.List;
import org.jspecify.annotations.Nullable;

/** An attack or any other performance as a list of things that happen at fixed ticks. Known to the server only. */
public record TimelineDefinition(String id, int durationTicks, List<Event> events) {
    public enum Type {
        ANIMATION, VFX, DAMAGE_WINDOW_START, DAMAGE_WINDOW_END, MARKER
    }

    /** Where a picture is: along with the owner, or for good at the place of the owner or target at that tick. */
    public enum Place {
        FOLLOW, SELF, TARGET
    }

    /**
     * @param name clip, effect, damage window or marker, by type
     * @param socket for effects that follow; null for the feet of the owner
     * @param durationTicks for effects at a fixed place: how long the server keeps telling late arrivals about it
     */
    public record Event(int tick, Type type, String name, @Nullable String socket, Place place, int durationTicks) {
    }

    public TimelineDefinition {
        // stable, so events of the same tick keep the order of the file
        events = events.stream().sorted(Comparator.comparingInt(Event::tick)).toList();
    }
}
