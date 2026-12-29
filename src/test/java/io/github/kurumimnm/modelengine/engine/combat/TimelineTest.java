package io.github.kurumimnm.modelengine.engine.combat;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Cue;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Start;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.netty.buffer.Unpooled;
import java.util.ArrayList;
import java.util.List;
import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.world.phys.Vec3;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class TimelineTest {
    private static final String EVENTS = """
            {"tick": 60, "type": "damage_window_start"}, {"tick": 0, "type": "animation", "clip": "charge"},
            {"tick": 10, "type": "vfx", "effect": "a:gather", "socket": "tip"}, {"tick": 60, "type": "marker", "name": "m"},
            {"tick": 140, "type": "damage_window_end"}""";

    private static TimelineDefinition parse(String events) throws ModelFormatException {
        return TimelineParser.parse("a:b", JsonParser.parseString(
                "{\"schemaVersion\": 1, \"durationTicks\": 180, \"events\": [" + events + "]}"));
    }

    private static class Log implements TimelineRun.Listener {
        final List<String> lines = new ArrayList<>();

        @Override
        public void event(Event e) {
            lines.add(e.type() + ":" + e.name());
        }

        @Override
        public void ended(boolean interrupted) {
            lines.add(interrupted ? "interrupted" : "finished");
        }
    }

    @Test
    void everyEventComesOnceAndInOrder() throws Exception {
        List<String> all = List.of("ANIMATION:charge", "VFX:a:gather", "DAMAGE_WINDOW_START:main", "MARKER:m",
                "DAMAGE_WINDOW_END:main", "finished");
        for (int step : new int[] {1, 7, 1000}) {
            Log log = new Log();
            TimelineRun run = new TimelineRun(parse(EVENTS), log);
            for (int t = 0; t <= 1000; t += step) {
                run.advance(t);
                run.advance(t);
            }
            assertEquals(all, log.lines, "step " + step);
        }
    }

    @Test
    void interruptionClosesTheWindowOnce() throws Exception {
        Log log = new Log();
        TimelineRun run = new TimelineRun(parse(EVENTS), log);
        run.advance(59);
        assertFalse(run.isOpen("main"));
        run.advance(60);
        assertTrue(run.isOpen("main"));
        run.interrupt();
        run.interrupt();
        run.advance(500);
        assertFalse(run.isOpen("main"));
        assertEquals(List.of("DAMAGE_WINDOW_END:main", "interrupted"), log.lines.subList(4, log.lines.size()));
    }

    @Test
    void aListenerMayInterrupt() throws Exception {
        TimelineRun[] run = new TimelineRun[1];
        Log log = new Log() {
            @Override
            public void event(Event e) {
                super.event(e);
                if (e.name().equals("a:gather")) {
                    run[0].interrupt();
                }
            }
        };
        run[0] = new TimelineRun(parse(EVENTS), log);
        run[0].advance(100);
        assertEquals(List.of("ANIMATION:charge", "VFX:a:gather", "interrupted"), log.lines);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "{\"tick\": 1, \"type\": \"damage_window_start\"}",
            "{\"tick\": 1, \"type\": \"damage_window_end\"}",
            "{\"tick\": 1, \"type\": \"damage_window_start\"}, {\"tick\": 2, \"type\": \"damage_window_start\"}",
            "{\"tick\": 181, \"type\": \"marker\", \"name\": \"m\"}",
            "{\"tick\": 1.5, \"type\": \"marker\", \"name\": \"m\"}",
            "{\"tick\": 1, \"type\": \"marker\"}",
            "{\"tick\": 1, \"type\": \"explode\"}",
            "{\"tick\": 1, \"type\": \"vfx\", \"effect\": \"Not An Id\"}",
            "{\"tick\": 1, \"type\": \"vfx\", \"effect\": \"a:b\", \"place\": \"self\"}",
            "{\"tick\": 1, \"type\": \"vfx\", \"effect\": \"a:b\", \"damage\": 5}"})
    void brokenTimelinesAreRefused(String events) {
        assertThrows(ModelFormatException.class, () -> parse(events));
    }

    @Test
    void messageSurvivesTheNetwork() {
        for (Target t : new Target[] {Target.NONE, new Target(7, null), new Target(-1, new Vec3(1, 2, 3))}) {
            Start s = new Start(5, 123456789012L, 180, -99, 42, new Vec3(1e6 + 0.1, -60, 3), 30, t,
                    List.of(new Cue(0, true, "charge", null), new Cue(10, false, "a:gather", "tip")));
            FriendlyByteBuf b = new FriendlyByteBuf(Unpooled.buffer());
            Start.CODEC.encode(b, s);
            assertEquals(s, Start.CODEC.decode(b));
            assertEquals(0, b.readableBytes());
        }
    }
}
