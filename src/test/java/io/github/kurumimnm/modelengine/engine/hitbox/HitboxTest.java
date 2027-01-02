package io.github.kurumimnm.modelengine.engine.hitbox;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Cue;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Start;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.List;
import net.minecraft.world.phys.Vec3;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class HitboxTest {
    private static final String GOOD = """
            {"schemaVersion": 1, "model": "a:b", "size": [1, 2], "parts": ["body"], "rest": [0, 0, 0, 1, 1, 1], "clips": {
             "rise": {"duration": 2, "loop": false, "frames": [[0, 0, 0, 1, 1, 1], [0, 1, 0, 1, 2, 1], [0, 4, 0, 1, 5, 1]]},
             "turn": {"duration": 1, "loop": true, "frames": [[0, 0, 0, 1, 1, 1], [0, 1, 0, 1, 2, 1], [0, 0, 0, 1, 1, 1]]},
             "still": {"duration": 1, "loop": true, "frames": [[3, 0, 0, 4, 1, 1]]}}}""";

    private static HitboxDefinition parse(String s) throws ModelFormatException {
        return HitboxDefinition.parse("a:b", JsonParser.parseString(s));
    }

    private static float[] at(String clip, double time) throws ModelFormatException {
        float[] out = new float[6];
        parse(GOOD).sample(clip, time, out);
        return out;
    }

    @Test
    void boxesFollowTheClip() throws ModelFormatException {
        assertArrayEquals(new float[] {0, 0.5f, 0, 1, 1.5f, 1}, at("rise", 0.5), 1e-5f);
        assertArrayEquals(new float[] {0, 2.5f, 0, 1, 3.5f, 1}, at("rise", 1.5), 1e-5f);
        assertArrayEquals(new float[] {0, 4, 0, 1, 5, 1}, at("rise", 9), 1e-5f);
        assertArrayEquals(new float[] {0, 0.5f, 0, 1, 1.5f, 1}, at("turn", 7.25), 1e-4f);
        assertArrayEquals(new float[] {3, 0, 0, 4, 1, 1}, at("still", 0.7), 1e-5f);
        assertArrayEquals(new float[] {0, 0, 0, 1, 1, 1}, at("unknown", 1), 1e-5f);
    }

    @ParameterizedTest
    @ValueSource(strings = {"\"schemaVersion\": 1>\"schemaVersion\": 2", "[1, 2]>[0, 2]", "[\"body\"]>[]", "[\"body\"]>[\"body\", \"body\"]",
            "\"rest\": [0, 0, 0, 1, 1, 1]>\"rest\": [0, 0, 0, 1, 1]", "\"rest\": [0, 0, 0>\"rest\": [2, 0, 0", "\"duration\": 2>\"duration\": 0",
            "[[3, 0, 0, 4, 1, 1]]>[]", "\"model\"> \"modle\""})
    void brokenFilesAreRefused(String change) {
        String[] c = change.split(">");
        assertThrows(ModelFormatException.class, () -> parse(GOOD.replace(c[0], c[1])));
    }

    @Test
    void stepsAreTheSameForPictureAndHitbox() {
        Locomotion l = new Locomotion("idle", "move", "turn", 0.25f, 2, 0.5f, 20);
        assertEquals("idle", l.next(null, 0.4f, 0));
        assertEquals("move", l.next("move", 0.4f, 0));
        assertEquals("turn", l.next("idle", 0, -30));
        assertEquals(1.5f, l.rate("move", 3), 1e-6);
        assertEquals(1, l.rate("idle", 3), 1e-6);
    }

    @Test
    void aTimelineShowsItsLastClip() {
        Start s = new Start(1, 100, 40, 0, 5, Vec3.ZERO, 0, Target.NONE,
                List.of(new Cue(0, true, "charge", null), new Cue(5, false, "a:spark", null), new Cue(20, true, "strike", null)));
        assertEquals(new ModelHitboxes.Playing("charge", 0.5), Timelines.playing(s, 110));
        assertEquals(new ModelHitboxes.Playing("strike", 0.25), Timelines.playing(s, 125));
        assertNull(Timelines.playing(s, 140));
        assertNull(Timelines.playing(s, 99));
    }

    @Test
    void theBoxOfAHeadTurnsAboutTheNeck() {
        float[] box = {-0.25f, 1, -1.5f, 0.25f, 1.5f, -0.5f};
        float[] right = ModelHitboxes.turned(box, 0, new float[] {0, 1.25f, 0}, 90, 0);
        assertArrayEquals(new float[] {0.5f, 1, -0.25f, 1.5f, 1.5f, 0.25f}, right, 1e-4f);
        float[] down = ModelHitboxes.turned(box, 0, new float[] {0, 1.25f, 0}, 0, 90);
        assertArrayEquals(new float[] {-0.25f, -0.25f, -0.25f, 0.25f, 0.75f, 0.25f}, down, 1e-4f);
    }
}
