package io.github.kurumimnm.modelengine.engine.mob;

import static org.junit.jupiter.api.Assertions.*;

import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import org.junit.jupiter.api.Test;

class MobDefinitionTest {
    private static final String FULL = """
            {"schemaVersion":1,"model":"a:b","kind":"hostile","flying":false,"health":30,"walkSpeed":0.8,"chaseSpeed":4,"damage":5,"armor":2,"knockbackResistance":0.3,"sight":20,
             "cooldown":15,"experience":7,"clips":{"idle":"idle","walk":"walk","run":"run","turnLeft":"l","turnRight":"r","walkSpeed":0.7,"runSpeed":5,"death":"die","deathSeconds":1.5},
             "attacks":[{"timeline":"a:b/mob/bite","parts":["head"],"damage":1.5,"reach":1.2,"extra":0.4}],"weak":{"head":2},
             "look":{"bones":["neck","head"],"pivot":[0,1,-0.5],"parts":["head"],"yaw":60,"pitch":35},
             "legs":[{"upper":"u","lower":"l","tip":[0,0,0]},{"upper":"u2","lower":"l2","foot":"f2","tip":[0,0,0]}],"still":["curl"]}""";

    private static MobDefinition parse(String json) throws ModelFormatException {
        return MobDefinition.parse("a:b", JsonParser.parseString(json));
    }

    @Test
    void everythingIsRead() throws Exception {
        MobDefinition d = parse(FULL);
        assertEquals(MobDefinition.Kind.HOSTILE, d.kind());
        assertEquals("die", d.clips().death());
        assertEquals("a:b/mob/bite", d.attacks().getFirst().timeline().toString());
        assertEquals(2, d.legs().size());
        assertTrue(d.still().contains("curl"));
        assertEquals("run", d.clips().steps(true, false).move());
        assertEquals(5, d.clips().steps(true, false).stride());
        assertEquals("r", d.clips().steps(false, true).turn());
    }

    @Test
    void aPartStandsForItsPiecesAndNotForLongerNames() throws Exception {
        MobDefinition d = parse(FULL);
        assertEquals(2, d.weakness("head"));
        assertEquals(2, d.weakness("head_2"));
        assertEquals(1, d.weakness("head_horn"));
        assertEquals(1, d.weakness("body"));
        assertTrue(d.attacks().getFirst().has("head_3"));
        assertFalse(d.attacks().getFirst().has("headset"));
    }

    @Test
    void littleIsEnoughAndMistakesAreRefused() throws Exception {
        MobDefinition d = parse("{\"schemaVersion\":1,\"kind\":\"passive\",\"clips\":{},\"attacks\":[]}");
        assertEquals("idle", d.clips().walk());
        assertNull(d.look());
        for (String[] r : new String[][] {{"hostile", "angry"}, {"\"health\":30", "\"health\":0"}, {"\"cooldown\"", "\"cooldwn\""}, {"[\"head\"],\"damage\"", "{},\"damage\""}}) {
            assertThrows(ModelFormatException.class, () -> parse(FULL.replace(r[0], r[1])), r[1]);
        }
    }
}
