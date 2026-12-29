package io.github.kurumimnm.modelengine.engine.combat;

import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Type;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Progress through one timeline. Every event is reported once, in order, whatever ticks were left out, and a damage
 * window that was opened is always closed, also when the run is broken off.
 */
public final class TimelineRun {
    public interface Listener {
        void event(Event event);

        /** @param interrupted false when the timeline came to its own end */
        default void ended(boolean interrupted) {
        }
    }

    private final TimelineDefinition definition;
    private final Listener listener;
    private final Map<String, Event> open = new LinkedHashMap<>();
    private int next;
    private boolean ended;

    public TimelineRun(TimelineDefinition definition, Listener listener) {
        this.definition = definition;
        this.listener = listener;
    }

    public TimelineDefinition definition() {
        return definition;
    }

    public boolean isEnded() {
        return ended;
    }

    /** Whether something may be hurt right now. */
    public boolean isOpen(String window) {
        return open.containsKey(window);
    }

    /** Reports everything up to and including a tick counted from the start. */
    public void advance(long tick) {
        // a listener may interrupt from inside an event
        while (!ended && next < definition.events().size() && definition.events().get(next).tick() <= tick) {
            Event e = definition.events().get(next++);
            if (e.type() == Type.DAMAGE_WINDOW_START) {
                open.put(e.name(), e);
            } else if (e.type() == Type.DAMAGE_WINDOW_END) {
                open.remove(e.name());
            }
            listener.event(e);
        }
        if (!ended && tick >= definition.durationTicks()) {
            end(false);
        }
    }

    public void interrupt() {
        if (!ended) {
            end(true);
        }
    }

    private void end(boolean interrupted) {
        ended = true;
        for (Event e : Map.copyOf(open).values()) {
            open.remove(e.name());
            listener.event(new Event(e.tick(), Type.DAMAGE_WINDOW_END, e.name(), null, e.place(), 0));
        }
        listener.ended(interrupted);
    }
}
