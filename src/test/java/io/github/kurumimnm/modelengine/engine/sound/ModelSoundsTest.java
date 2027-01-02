package io.github.kurumimnm.modelengine.engine.sound;

import static org.junit.jupiter.api.Assertions.*;

import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.List;
import org.junit.jupiter.api.Test;

class ModelSoundsTest {
    private static ModelSounds parse(String json) throws ModelFormatException {
        return ModelSounds.parse("a:b", JsonParser.parseString(json));
    }

    private static List<Float> between(double from, double to, boolean loop) throws ModelFormatException {
        List<ModelSounds.Cue> cues = parse("""
                {"schemaVersion":1,"clips":{"walk":[{"time":0,"sound":"a.b:step"},{"time":0.4,"sound":"a.b:step","volume":0.5,"pitch":1.2}]},"voice":{}}""").clips().get("walk");
        return ModelSounds.between(cues, from, to, 1, loop).stream().map(ModelSounds.Cue::time).toList();
    }

    @Test
    void everySoundIsHeardOnceWhereverTheTicksFall() throws Exception {
        assertEquals(List.of(0f), between(-1e-6, 0, true));
        assertEquals(List.of(), between(0, 0.3, true));
        assertEquals(List.of(0.4f), between(0.3, 0.45, true));
        assertEquals(List.of(0f), between(0.95, 1.02, true));
        assertEquals(List.of(0.4f), between(7.38, 7.42, true));
        assertEquals(List.of(), between(1.38, 1.42, false));
        for (double step : new double[] {0.05, 0.07, 0.11}) {
            int heard = 0;
            double last = -1e-6;
            for (double t = 0; t <= 10.2; last = t, t += step) {
                heard += between(last, t, true).size();
            }
            assertEquals(21, heard, "ticks of " + step);
        }
    }

    @Test
    void theVoiceCarriesAsFarAsItWasMade() throws Exception {
        ModelSounds s = parse("""
                {"schemaVersion":1,"clips":{},"voice":{"hurt":{"sound":"a.b:cry","range":40}}}""");
        assertEquals("a.b:cry", s.voice().get("hurt").location().toString());
        assertEquals(40, s.voice().get("hurt").getRange(1));
        assertNull(s.voice().get("death"));
    }

    @Test
    void brokenFilesAreRefused() {
        for (String bad : new String[] {"{\"schemaVersion\":2,\"clips\":{},\"voice\":{}}", "{\"schemaVersion\":1,\"clips\":{\"a\":{}},\"voice\":{}}",
                "{\"schemaVersion\":1,\"clips\":{\"a\":[{\"time\":0,\"sound\":\"A B\"}]},\"voice\":{}}", "{\"schemaVersion\":1,\"clips\":[],\"voice\":{}}"}) {
            assertThrows(ModelFormatException.class, () -> parse(bad), bad);
        }
    }
}
