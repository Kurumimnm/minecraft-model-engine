package io.github.kurumimnm.modelengine.engine.animation;

import static org.junit.jupiter.api.Assertions.*;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import io.github.kurumimnm.modelengine.engine.model.ModelParser;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;
import java.util.stream.Stream;
import org.joml.Matrix4f;
import org.joml.Quaternionf;
import org.joml.Vector3f;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

class AnimationTest {
    private static final Path WALKER = Path.of("src/testmod/resources/assets/example/model_engine/walker");
    private static ModelDefinition model;
    private static final Map<String, AnimationClip> CLIPS = new HashMap<>();

    private static JsonElement json(Path p) throws IOException {
        return JsonParser.parseString(Files.readString(p));
    }

    @BeforeAll
    static void load() throws Exception {
        model = ModelParser.parse(json(WALKER.resolve("model.json")));
        for (var e : model.animationPaths().entrySet()) {
            CLIPS.put(e.getKey(), AnimationParser.parse(e.getKey(), json(WALKER.resolve(e.getValue())), model));
        }
    }

    private static float distance(Pose a, Pose b) {
        float worst = 0;
        for (int i = 0; i < model.bones().size(); i++) {
            for (Vector3f v : new Vector3f[] {new Vector3f(), new Vector3f(0, -0.8f, 0), new Vector3f(0, 0, 0.6f)}) {
                worst = Math.max(worst, a.matrix(i).transformPosition(new Vector3f(v))
                        .distance(b.matrix(i).transformPosition(new Vector3f(v))));
            }
        }
        return worst;
    }

    private static Pose at(Animator a, double t) {
        Pose p = new Pose(model);
        a.apply(t, p);
        p.update();
        return p;
    }

    /** The numbers come from the Python tool, which never shares code with this. */
    @Test
    void posesAgreeWithTheConverter() throws Exception {
        for (JsonElement row : JsonParser.parseString(Files.readString(Path.of("src/test/resources/walker_samples.json"))).getAsJsonArray()) {
            JsonObject o = row.getAsJsonObject();
            Pose p = new Pose(model);
            CLIPS.get(o.get("clip").getAsString()).sample(o.get("time").getAsDouble(), p);
            p.update();
            for (var e : o.getAsJsonObject("bones").entrySet()) {
                Matrix4f m = p.matrix(model.boneIndex(e.getKey()));
                for (int i = 0; i < 12; i++) {
                    int n = i;
                    assertEquals(e.getValue().getAsJsonArray().get(i).getAsFloat(), m.get(i / 3, i % 3), 2e-5f,
                            () -> o.get("clip") + " " + o.get("time") + " " + e.getKey() + " " + n);
                }
            }
        }
    }

    /** Bent parts: vertices agree with the Python tool, normals stay normal, and the bounds hold every vertex. */
    @Test
    void meshesBendLikeInTheConverter() throws Exception {
        Path root = WALKER.resolveSibling("pennant");
        ModelDefinition d = ModelParser.parse(json(root.resolve("model.json")));
        AnimationClip sway = AnimationParser.parse("sway", json(root.resolve("animations/sway.json")), d);
        ModelGeometry g = new ModelGeometry(d);
        assertEquals(2, g.meshes().size());
        for (JsonElement row : JsonParser.parseString(Files.readString(Path.of("src/test/resources/pennant_samples.json"))).getAsJsonArray()) {
            JsonObject o = row.getAsJsonObject();
            Pose p = new Pose(d);
            sway.sample(o.get("time").getAsDouble(), p);
            p.update();
            float[] box = g.bounds(p.snapshot(), new Matrix4f());
            for (ModelDefinition.Mesh m : g.meshes()) {
                float[] v = ModelGeometry.deform(m, g.skin(p.snapshot()));
                var want = o.getAsJsonObject("meshes").getAsJsonArray(m.name());
                assertEquals(want.size(), m.vertices());
                for (int i = 0; i < want.size(); i++) {
                    for (int a = 0; a < 3; a++) {
                        assertEquals(want.get(i).getAsJsonArray().get(a).getAsFloat(), v[i * 6 + a], 2e-5f);
                        assertTrue(v[i * 6 + a] >= box[a] - 1e-4f && v[i * 6 + a] <= box[a + 3] + 1e-4f);
                    }
                    assertEquals(1, new Vector3f(v[i * 6 + 3], v[i * 6 + 4], v[i * 6 + 5]).length(), 1e-4);
                }
            }
        }
    }

    private static AnimationClip clip(boolean loop, float duration, boolean step, float[] times, float... x) {
        float[] v = new float[times.length * 3];
        for (int i = 0; i < x.length; i++) {
            v[i * 3] = x[i];
        }
        return new AnimationClip("c", duration, loop,
                List.of(new AnimationClip.Track(0, AnimationClip.Channel.TRANSLATION, step, times, v)),
                List.of(new AnimationClip.Event(0, "start"), new AnimationClip.Event(duration / 2, "middle"),
                        new AnimationClip.Event(duration, "end")));
    }

    private static float x(AnimationClip c, double t) {
        Pose p = new Pose(model);
        c.sample(t, p);
        return p.translation[0].x;
    }

    @Test
    void stepHoldsLinearBlendsAndTheEndsAreClamped() {
        float[] t = {0.5f, 1, 2};
        AnimationClip line = clip(false, 2, false, t, 1, 3, 5);
        assertEquals(1, x(line, -1));
        assertEquals(1, x(line, 0.2));
        assertEquals(2, x(line, 0.75), 1e-6);
        assertEquals(3, x(line, 1));
        assertEquals(5, x(line, 9));
        AnimationClip step = clip(true, 2, true, t, 1, 3, 5);
        assertEquals(1, x(step, 0.999));
        assertEquals(3, x(step, 1.999));
        assertEquals(1, x(step, 2));                       // the loop begins again
        assertEquals(3, x(step, 1.5 + 2 * 1_000_000));     // and stays exact after days
    }

    @Test
    void rotationsGoTheShortWay() {
        Quaternionf b = new Quaternionf().rotateY((float) Math.toRadians(40)).mul(-1);
        AnimationClip c = new AnimationClip("r", 1, false, List.of(new AnimationClip.Track(0, AnimationClip.Channel.ROTATION,
                false, new float[] {0, 1}, new float[] {0, 0, 0, 1, b.x, b.y, b.z, b.w})), List.of());
        Pose p = new Pose(model);
        c.sample(0.5, p);
        assertEquals(20, Math.toDegrees(p.rotation[0].angle()), 1e-3);
    }

    @Test
    void crossfadeStartsWhereThePoseWasAndEndsInTheNewClip() {
        Animator a = new Animator(model, CLIPS);
        assertTrue(a.play("move", 0, 0.3f));
        Pose before = at(a, 0.4);
        assertTrue(a.play("idle", 0.4, 0.3f));
        assertTrue(distance(before, at(a, 0.4)) < 1e-5f);
        Animator idle = new Animator(model, CLIPS);
        idle.play("idle", 0.4, 0);
        assertTrue(distance(at(a, 0.55), at(idle, 0.55)) > 0.01f);
        assertTrue(distance(at(a, 0.71), at(idle, 0.71)) < 1e-5f);
        assertEquals(1, a.layers());
    }

    @Test
    void interruptedFadesNeverJump() {
        Animator a = new Animator(model, CLIPS);
        String[] names = {"idle", "move", "turn", "move", "idle", "turn"};
        a.play("idle", 0, 0);
        Pose last = at(a, 0);
        int n = 0;
        float worst = 0;
        for (double t = 0; t < 3; t += 1 / 240.0) {
            if (t > n * 0.11 && n < names.length) {         // far shorter than the fade
                a.play(names[n++], t, 0.4f);
            }
            Pose p = at(a, t);
            worst = Math.max(worst, distance(p, last));
            last = p;
        }
        assertTrue(worst < 0.03f, "moved " + worst + " blocks in 1/240 s");
    }

    @Test
    void applyingTwiceOrRarelyGivesTheSamePose() {
        Animator a = new Animator(model, CLIPS);
        Animator b = new Animator(model, CLIPS);
        for (Animator x : List.of(a, b)) {
            x.play("idle", 0, 0.2f);
            x.play("move", 1, 0.2f);
        }
        for (double t = 1; t < 1.7; t += 0.003) {
            at(a, t);
            at(a, t);
        }
        assertEquals(0, distance(at(a, 1.7), at(b, 1.7)), 1e-6f);
    }

    @Test
    void speedChangesKeepThePhaseAndUnknownClipsChangeNothing() {
        Animator a = new Animator(model, CLIPS);
        a.play("move", 0, 0);
        a.setSpeed(2, 0.5f);
        assertEquals(2, a.time(2), 1e-9);
        assertEquals(2.5, a.time(3), 1e-9);
        assertFalse(a.play("nothing", 3, 0));
        assertEquals("move", a.current());
        assertFalse(a.finished(100));
    }

    @Test
    void eventsFireOncePerPass() {
        AnimationClip c = clip(true, 1, false, new float[] {0}, 0);
        List<String> seen = new ArrayList<>();
        double t = 0;
        for (double step : new double[] {0, 0.05, 0.05, 0.4, 0.0, 0.03, 0.5, 0.97, 0.01}) {
            c.events(t, t + step, e -> seen.add(e.name()));
            t += step;
        }
        // 0 to 2.01: starts at 0, 1, 2; middles at 0.5, 1.5; ends coincide with the next start
        assertEquals(3, seen.stream().filter("start"::equals).count());
        assertEquals(2, seen.stream().filter("middle"::equals).count());
        seen.clear();
        c.events(5, 1000, e -> seen.add(e.name()));
        assertTrue(seen.size() <= 3, "a long pause must not flood");
    }

    @Test
    void clipsThatEndReportTheEndOnceAndPollingDoesNotRepeat() {
        Animator a = new Animator(model, Map.of("c", clip(false, 1, false, new float[] {0}, 0), "idle", CLIPS.get("idle")));
        a.play("c", 10, 0);
        List<String> seen = new ArrayList<>();
        for (double t = 10; t < 13; t += 0.05) {
            a.pollEvents(t, e -> seen.add(e.name()));
            a.pollEvents(t, e -> seen.add(e.name()));
        }
        assertEquals(List.of("start", "middle", "end"), seen);
        assertTrue(a.finished(13));
        seen.clear();
        a.start("c", 20, 0, 0, 1);
        a.pollEvents(20.1, e -> seen.add(e.name()));
        a.play("idle", 20.2, 0.5f);                       // interrupted: the rest must stay silent
        a.pollEvents(22, e -> seen.add(e.name()));
        assertEquals(List.of("start"), seen);
    }

    @Test
    void periodicMotionRepeats() {
        PeriodicMotion m = new PeriodicMotion(0, false, new Vector3f(0, 1, 0), 0.5f, 2, 0);
        Pose p = new Pose(model);
        float y = p.translation[0].y;
        m.apply(0.5, p);
        assertEquals(y + 0.5f, p.translation[0].y, 1e-6);
        m.apply(1.5, p);
        assertEquals(y, p.translation[0].y, 1e-6);
        assertThrows(IllegalArgumentException.class, () -> new PeriodicMotion(0, true, new Vector3f(0, 2, 0), 1, 1, 0));
    }

    private static FollowChain tail() {
        int[] links = Stream.of("tail_1", "tail_2", "tail_3", "tail_4").mapToInt(model::boneIndex).toArray();
        return new FollowChain(model, links, 0.08f, 1, (float) Math.toRadians(70));
    }

    /** World heading of a link in degrees after turning on the spot by {@code speed} degrees a second. */
    private static float[] spin(int fps, double seconds, float speed) {
        FollowChain chain = tail();
        Pose p = new Pose(model);
        Quaternionf root = new Quaternionf();
        double t = 0;
        for (int i = 0; i <= Math.round(seconds * fps); i++) {
            t = i / (double) fps;
            root.rotationY((float) Math.toRadians(speed * t));
            p.reset();
            chain.apply(t, root, p);
        }
        p.update();
        float[] out = new float[4];
        for (int i = 0; i < 4; i++) {
            Vector3f d = new Matrix4f().rotation(root).mul(p.matrix(model.boneIndex("tail_" + (i + 1))))
                    .transformDirection(new Vector3f(0, 0, 1));
            out[i] = (float) Math.toDegrees(Math.atan2(d.x, d.z)) - speed * (float) t;
        }
        return out;
    }

    @Test
    void chainLagsByItsDelayAtAnyFrameRate() {
        for (int fps : new int[] {20, 60, 144, 500}) {
            float[] lag = spin(fps, 0.7, 90);
            for (int i = 0; i < 4; i++) {
                assertEquals(-90 * 0.08f * (i + 1), lag[i], 0.2f, "link " + i + " at " + fps + " fps");
            }
        }
        assertEquals(-70, spin(60, 0.5, 300)[3], 0.5f);     // 96 degrees behind, held at the limit
    }

    @Test
    void chainStaysAttachedSettlesAndForgetsGaps() {
        FollowChain chain = tail();
        Pose p = new Pose(model);
        Pose rest = new Pose(model);
        Quaternionf root = new Quaternionf();
        for (int i = 0; i < 60; i++) {
            p.reset();
            chain.apply(i / 60.0, root.rotationY(i * 0.05f), p);
        }
        for (int i = 0; i < p.translation.length; i++) {
            assertEquals(rest.translation[i], p.translation[i]);
        }
        p.reset();
        chain.apply(5, root.rotationY(3), p);               // not drawn for four seconds
        p.update();
        assertTrue(distance(p, rest) < 1e-4f);
        assertThrows(IllegalArgumentException.class, () -> new FollowChain(model,
                new int[] {model.boneIndex("tail_2"), model.boneIndex("tail_1")}, 0.1f, 1, 1));
    }

    @Test
    void locomotionChoosesClipsWithoutFlicker() {
        Locomotion l = new Locomotion("idle", "move", "turn", 0.2f, 2.5f, 0.5f, 30);
        Animator a = new Animator(model, CLIPS);
        l.update(a, 0, 0, 0);
        assertEquals("idle", a.current());
        l.update(a, 1, 0.55f, 0);
        assertEquals("move", a.current());
        l.update(a, 2, 0.45f, 0);
        assertEquals("move", a.current());
        l.update(a, 3, 0.1f, 50);
        assertEquals("turn", a.current());
        double t = a.time(3);
        l.update(a, 4, 5, 0);
        l.update(a, 5, 5, 0);
        assertEquals(2, a.time(5) - a.time(4), 1e-6);       // twice the stride, twice as fast
        assertEquals(0, t, 1e-6);
    }

    static Stream<Arguments> broken() {
        return Stream.of(
                bad("cubic", o -> track(o).addProperty("interpolation", "cubic")),
                bad("bone", o -> track(o).addProperty("bone", "nope")),
                bad("channel", o -> track(o).addProperty("channel", "weights")),
                bad("double", o -> o.getAsJsonArray("tracks").add(track(o).deepCopy())),
                bad("version", o -> o.addProperty("schemaVersion", 2)),
                bad("duration", o -> o.addProperty("duration", 0)),
                bad("missing loop", o -> o.remove("loop")),
                bad("order", o -> track(o).add("times", JsonParser.parseString("[0.5,0.1]"))),
                bad("count", o -> track(o).getAsJsonArray("values").remove(0)),
                bad("quaternion", o -> track(o).getAsJsonArray("values").set(0, JsonParser.parseString("[0,0,0,3]"))),
                bad("event", o -> o.add("events", JsonParser.parseString("[{\"time\":99,\"name\":\"x\"}]"))));
    }

    private static Arguments bad(String name, Consumer<JsonObject> change) {
        return Arguments.of(name, change);
    }

    private static JsonObject track(JsonObject o) {
        return o.getAsJsonArray("tracks").get(0).getAsJsonObject();
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("broken")
    void refuses(String name, Consumer<JsonObject> change) throws Exception {
        JsonObject o = json(WALKER.resolve("animations/turn.json")).getAsJsonObject();
        change.accept(o);
        assertThrows(ModelFormatException.class, () -> AnimationParser.parse("turn", o, model));
    }
}
