package io.github.kurumimnm.modelengine.engine.vfx;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import io.github.kurumimnm.modelengine.engine.model.ModelParser;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import org.joml.Matrix4f;
import org.joml.Quaternionf;
import org.joml.Vector3d;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class EffectTest {
    private static final Anchor ORIGIN = new Anchor(0, 0, 0, new Quaternionf(), 1);
    private static final EffectInstance.View VIEW = new EffectInstance.View(0, 0, 0, new Quaternionf(), 1);

    private static EffectDefinition parse(String layers) throws ModelFormatException {
        return EffectParser.parse("a:b", JsonParser.parseString(
                "{\"schemaVersion\": 1, \"fade\": 0.5, \"layers\": [" + layers + "]}"));
    }

    private static EffectInstance at(String layers, Anchor anchor) throws ModelFormatException {
        EffectInstance e = new EffectInstance(parse(layers), 7, 0);
        e.follow(0, anchor);
        return e;
    }

    private static Quads draw(EffectInstance e, double time, Vector3d target, EffectInstance.View view, Surroundings world) {
        Map<Quads.Look, Quads> out = new HashMap<>();
        e.draw(time, target, view, world, out);
        assertTrue(out.size() <= 1);
        return out.isEmpty() ? new Quads() : out.values().iterator().next();
    }

    private static Quads draw(EffectInstance e, double time) {
        return draw(e, time, null, VIEW, Surroundings.EMPTY);
    }

    /** Smallest x, y, z, then largest. */
    private static float[] box(Quads q) {
        float[] b = {9e9f, 9e9f, 9e9f, -9e9f, -9e9f, -9e9f};
        for (int i = 0; i < q.vertices; i++) {
            for (int k = 0; k < 3; k++) {
                b[k] = Math.min(b[k], q.data[i * 5 + k]);
                b[k + 3] = Math.max(b[k + 3], q.data[i * 5 + k]);
            }
        }
        return b;
    }

    private static float[] shown(Quads q) {
        return Arrays.copyOf(q.data, q.vertices * 5);
    }

    private static final String SPARKS = """
            {"type": "emitter", "duration": 2, "rate": 40, "burst": 5, "life": [0.3, 0.8], "speed": [1, 3], "spread": 60,
             "shape": "sphere", "gravity": 5, "drag": 1, "spin": 90}""";

    @Test
    void joiningLateShowsTheSame() throws Exception {
        EffectInstance early = at(SPARKS, ORIGIN);
        for (double t = 0; t < 1.5; t += 0.01) {
            early.follow(t, ORIGIN);
            draw(early, t);
        }
        // whoever comes at 0.7 has seen everything that can still be alive at 1.5
        EffectInstance late = new EffectInstance(parse(SPARKS), 7, 0);
        for (double t = 0.7; t < 1.5; t += 0.03) {
            late.follow(t, ORIGIN);
        }
        early.follow(1.5, ORIGIN);
        late.follow(1.5, ORIGIN);
        Quads a = draw(early, 1.5);
        assertTrue(a.vertices > 200);
        assertArrayEquals(shown(a), shown(draw(late, 1.5)), 1e-5f);
        EffectInstance other = new EffectInstance(parse(SPARKS), 8, 0);
        other.follow(1.5, ORIGIN);
        assertFalse(Arrays.equals(shown(a), shown(draw(other, 1.5))));
    }

    @Test
    void particlesStayBehindOnlyInTheWorld() throws Exception {
        String p = "{\"type\": \"emitter\", \"duration\": 1, \"burst\": 1, \"life\": 1, \"speed\": 0, \"size\": 0.2, \"space\": \"%s\"}";
        for (String space : new String[] {"world", "anchor"}) {
            EffectInstance e = at(p.formatted(space), ORIGIN);
            e.follow(0.5, new Anchor(10, 0, 0, new Quaternionf(), 1));
            assertEquals(space.equals("world") ? 0.1f : 10.1f, box(draw(e, 0.5))[3], 1e-5f);
        }
    }

    @Test
    void gatheringEndsInTheMiddle() throws Exception {
        EffectInstance e = at("""
                {"type": "emitter", "duration": 0.5, "burst": 100, "life": 1, "shape": "sphere", "extent": [3, 3, 3],
                 "motion": "inward", "space": "anchor", "size": 0.001}""", ORIGIN);
        assertTrue(box(draw(e, 0.01))[3] > 2);
        assertEquals(0, box(draw(e, 0.9999))[3], 0.01f);
        assertTrue(e.isOver(1.5));
    }

    @Test
    void interruptionFadesAndEnds() throws Exception {
        EffectInstance e = at(SPARKS, ORIGIN);
        e.stop(1);
        e.stop(3);
        assertFalse(e.isOver(1.2));
        int before = draw(e, 1).colours[0] >>> 24;
        int after = draw(e, 1.25).colours[0] >>> 24;
        assertEquals(255, before);
        assertEquals(128, after, 1);
        // nothing is born after the stop
        EffectInstance going = at(SPARKS, ORIGIN);
        assertTrue(draw(e, 1.25).vertices < draw(going, 1.25).vertices);
        assertTrue(e.isOver(1.5));
        assertEquals(0, draw(e, 1.6).vertices);
    }

    @Test
    void beamReachesTheWallOrTheTarget() throws Exception {
        String b = "{\"type\": \"beam\", \"duration\": 1, \"length\": 10, \"width\": 0.5%s}";
        Surroundings wall = new Surroundings() {
            @Override
            public double free(double x, double y, double z, double dx, double dy, double dz, double length) {
                assertEquals(-1, dz, 1e-6);
                return Math.min(length, 4);
            }

            @Override
            public void tops(double x0, double z0, double x1, double z1, double low, double high, Top out) {
            }
        };
        assertArrayEquals(new float[] {-0.25f, -0.25f, -4, 0.25f, 0.25f, 0},
                box(draw(at(b.formatted(""), ORIGIN), 0.5, null, VIEW, wall)), 1e-5f);
        assertEquals(-10, box(draw(at(b.formatted(", \"stopAtBlocks\": false"), ORIGIN), 0.5, null, VIEW, wall))[2], 1e-5f);
        String aimed = b.formatted(", \"aim\": \"target\"");
        assertEquals(0, draw(at(aimed, ORIGIN), 0.5).vertices);
        assertEquals(6, box(draw(at(aimed, ORIGIN), 0.5, new Vector3d(6, 0, 0), VIEW, Surroundings.EMPTY))[3], 1e-5f);
        assertEquals(10, box(draw(at(aimed, ORIGIN), 0.5, new Vector3d(50, 0, 0), VIEW, Surroundings.EMPTY))[3], 1e-5f);
    }

    @Test
    void farFromTheOriginNothingGetsCoarse() throws Exception {
        String b = "{\"type\": \"beam\", \"duration\": 1, \"length\": 3, \"width\": 0.1}";
        float[] near = shown(draw(at(b, ORIGIN), 0.5));
        double far = 29_000_000.3;
        float[] there = shown(draw(at(b, new Anchor(far, 70, -far, new Quaternionf(), 1)), 0.5, null,
                new EffectInstance.View(far, 70, -far, new Quaternionf(), 1), Surroundings.EMPTY));
        assertArrayEquals(near, there, 1e-6f);
    }

    @Test
    void lightningMeetsBothEndsAndGlowFollowsIt() throws Exception {
        String l = "{\"type\": \"lightning\", \"duration\": 1, \"length\": 8, \"width\": 0, \"variation\": 3, \"segments\": 10%s}";
        // width 0 draws nothing, so use a hair
        l = l.replace("\"width\": 0", "\"width\": 0.0001");
        Quads q = draw(at(l.formatted(", \"branches\": 0"), ORIGIN), 0.5);
        float[] b = box(q);
        assertEquals(0, b[5], 1e-3f);
        assertEquals(-8, b[2], 1e-3f);
        assertTrue(b[3] - b[0] > 0.2, "it is crooked");
        Quads second = draw(at("{\"type\": \"flash\", \"duration\": 1}," + l.formatted(", \"branches\": 0"), ORIGIN), 0.5);
        assertArrayEquals(shown(q), shown(second));
        assertNotEquals(q.vertices, draw(at(l.formatted(", \"branches\": 3"), ORIGIN), 0.5).vertices);
    }

    @Test
    void trailFollowsTheWayAndLeavesNoAngles() throws Exception {
        EffectInstance e = new EffectInstance(parse("""
                {"type": "trail", "duration": 1, "from": [0.9, 0, 0], "to": [1, 0, 0], "life": 0.3}"""), 1, 0);
        // a half turn seen in only seven pictures
        for (int i = 0; i <= 6; i++) {
            e.follow(i * 0.05, new Anchor(0, 0, 0, new Quaternionf().rotationY((float) Math.PI * i / 6), 1));
        }
        Quads q = draw(e, 0.3);
        assertTrue(q.vertices > 4 * 30);
        for (int i = 0; i < q.vertices; i++) {
            double r = Math.hypot(q.data[i * 5], q.data[i * 5 + 2]);
            assertEquals(q.data[i * 5 + 4] == 1 ? 0.9 : 1, r, 1e-4);
        }
        assertEquals(1, box(q)[3], 1e-3f);
        assertEquals(-1, box(q)[0], 1e-3f);
        // a point moving on a circle is rounded as well
        AnchorPath path = new AnchorPath();
        for (int i = 0; i <= 12; i++) {
            path.add(i, new Anchor(Math.cos(i * Math.PI / 6), 0, Math.sin(i * Math.PI / 6), new Quaternionf(), 1), 100);
        }
        Anchor half = path.at(5.5);
        assertEquals(1, Math.hypot(half.x(), half.z()), 0.005);
    }

    @Test
    void pathForgetsAndNeverInvents() {
        AnchorPath path = new AnchorPath();
        for (int i = 10; i < 1000; i++) {
            path.add(i, new Anchor(i, 0, 0, new Quaternionf(), 1), 5);
        }
        assertEquals(995.5, path.at(995.5).x(), 1e-9);
        assertNull(path.at(900));
        path.add(500, ORIGIN, 5);
        assertEquals(999, path.last().x());
    }

    @Test
    void decalCoversTheGroundExactly() throws Exception {
        Surroundings ground = new Surroundings() {
            @Override
            public double free(double x, double y, double z, double dx, double dy, double dz, double length) {
                return length;
            }

            @Override
            public void tops(double x0, double z0, double x1, double z1, double low, double high, Top out) {
                for (int x = (int) Math.floor(x0); x <= Math.floor(x1); x++) {
                    for (int z = (int) Math.floor(z0); z <= Math.floor(z1); z++) {
                        out.accept(x, z, x + 1, z + 1, x < 0 ? 0 : 0.5);
                    }
                }
            }
        };
        Quads q = draw(at("{\"type\": \"decal\", \"duration\": 1, \"size\": 3, \"spin\": 50}",
                new Anchor(0.3, 0, 0.4, new Quaternionf(), 1)), 0.5, null, VIEW, ground);
        double area = 0;
        double uv = 0;
        for (int i = 0; i < q.vertices; i += 4) {
            for (int k = 1; k < 3; k++) {
                area += cross(q.data, i, i + k, i + k + 1, 0, 2);
                uv += cross(q.data, i, i + k, i + k + 1, 3, 4);
            }
        }
        assertEquals(9, Math.abs(area), 1e-4);
        assertEquals(1, Math.abs(uv), 1e-5);
        assertEquals(0.51f, box(q)[4], 1e-6f);
    }

    private static double cross(float[] d, int a, int b, int c, int u, int v) {
        return ((d[b * 5 + u] - d[a * 5 + u]) * (d[c * 5 + v] - d[a * 5 + v])
                - (d[c * 5 + u] - d[a * 5 + u]) * (d[b * 5 + v] - d[a * 5 + v])) / 2;
    }

    @Test
    void shakeIsBoundedSmoothAndLocal() throws Exception {
        EffectInstance e = at("{\"type\": \"camera_shake\", \"duration\": 2, \"strength\": 3, \"radius\": 10}", ORIGIN);
        float[] last = null;
        for (double t = 0.001; t < 2; t += 0.001) {
            float[] s = new float[3];
            e.shake(t, 5, 0, 0, s);
            for (int k = 0; k < 3; k++) {
                assertTrue(Math.abs(s[k]) <= 1.5f);
                assertTrue(last == null || Math.abs(s[k] - last[k]) < 0.06f);
            }
            last = s;
        }
        float[] far = new float[3];
        e.shake(1, 11, 0, 0, far);
        assertArrayEquals(new float[3], far);
        assertEquals(0, e.flash(1, 0, 0, 0));
    }

    @Test
    void boundsHoldEverything() throws Exception {
        String[] layers = {SPARKS, "{\"type\": \"beam\", \"duration\": 2, \"length\": 5, \"direction\": [1, 1, 0]}",
                "{\"type\": \"lightning\", \"duration\": 2, \"length\": 5, \"jitter\": 1, \"branches\": 9}",
                "{\"type\": \"shockwave\", \"duration\": 2, \"radius\": 3, \"height\": 2, \"lean\": 1}",
                "{\"type\": \"ring\", \"duration\": 2, \"radius\": [[0, 0], [1, 6]], \"offset\": [0, 4, 0]}",
                "{\"type\": \"trail\", \"duration\": 2, \"life\": 1, \"to\": [0, 0, -4]}",
                "{\"type\": \"decal\", \"duration\": 2, \"size\": 5, \"drape\": false, \"spin\": 45}"};
        for (String l : layers) {
            for (long seed = 0; seed < 20; seed++) {
                EffectInstance e = new EffectInstance(parse(l), seed, 0);
                for (double t = 0; t < 2; t += 0.1) {
                    e.follow(t, new Anchor(t * 5, 0, 0, new Quaternionf().rotationXYZ((float) t, (float) t * 3, 0), 1.5f));
                    float[] b = box(draw(e, t));
                    double[] all = e.bounds();
                    for (int k = 0; k < 3; k++) {
                        assertTrue(b[k] >= all[k] && b[k + 3] <= all[k + 3], l + " at " + t);
                    }
                }
            }
        }
    }

    @Test
    void curves() throws Exception {
        EffectDefinition d = parse("""
                {"type": "ring", "duration": 1, "radius": {"keys": [[0, 0], [0.5, 2], [1, 4]], "ease": "step"},
                 "width": [[0.2, 1], [0.4, 3]], "color": [[0, "#ff0000"], [1, "#0000ff80"]]}""");
        EffectDefinition.Ring r = (EffectDefinition.Ring) d.layers().getFirst();
        assertEquals(0, r.radius().at(0.49f));
        assertEquals(2, r.radius().at(0.5f));
        assertEquals(4, r.radius().at(1));
        assertEquals(1, r.width().at(0));
        assertEquals(2, r.width().at(0.3f), 1e-6f);
        assertEquals(3, r.width().at(0.9f));
        assertEquals(0xFFFF0000, r.colour().colour(0, 1, 1));
        assertEquals(0x800000FF, r.colour().colour(1, 1, 1));
        assertEquals(0xC0800080, r.colour().colour(0.5f, 1, 1));
    }

    @Test
    void clockIsSmoothWhenTheServerCorrectsIt() {
        EffectClock c = new EffectClock();
        double last = c.update(1000, 0, true);
        for (int i = 1; i < 2000; i++) {
            double local = i / 3.0;
            // the server lags and pulls the time back by half a tick every second
            double server = 1000 + local - Math.floor(local / 20) * 0.5;
            double now = c.update(server, local, true);
            assertTrue(now >= last && now - last < 0.7, "step " + (now - last));
            assertTrue(Math.abs(now - server) < 1.5);
            last = now;
        }
        double stopped = last + 1;
        for (int i = 0; i < 200; i++) {
            c.update(stopped, 5000, false);
        }
        assertEquals(stopped, c.now(), 1e-6);
        assertEquals(9000, c.update(9000, 5001, true));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "",
            "{\"type\": \"laser\", \"duration\": 1}",
            "{\"type\": \"beam\"}",
            "{\"type\": \"beam\", \"duration\": -1}",
            "{\"type\": \"beam\", \"duration\": 1, \"widht\": 2}",
            "{\"type\": \"beam\", \"duration\": 1, \"direction\": [0, 0, 0]}",
            "{\"type\": \"beam\", \"duration\": 1, \"color\": \"red\"}",
            "{\"type\": \"beam\", \"duration\": 1, \"width\": [[0, 1], [0, 2]]}",
            "{\"type\": \"beam\", \"duration\": 1, \"width\": [[0, 1], [2, 2]]}",
            "{\"type\": \"beam\", \"duration\": 1, \"blend\": \"multiply\"}",
            "{\"type\": \"emitter\", \"duration\": 1}",
            "{\"type\": \"emitter\", \"duration\": 60, \"rate\": 1000, \"life\": 10}",
            "{\"type\": \"emitter\", \"duration\": 1, \"rate\": 10, \"life\": [2, 1]}",
            "{\"type\": \"decal\", \"duration\": 1, \"texture\": \"no path\"}"})
    void brokenEffectsAreRefused(String layers) {
        assertThrows(ModelFormatException.class, () -> parse(layers));
    }

    /** A cube of two blocks that one bone moves. */
    private static Figure figure(double x) throws ModelFormatException {
        ModelDefinition d = ModelParser.parse(JsonParser.parseString("""
                {"schemaVersion": 1, "id": "a:b", "unit": "block", "textureSize": [16, 16],
                 "bones": [{"id": "b", "parent": null, "translation": [0, 1, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]}],
                 "cuboids": [{"id": "c", "bone": "b", "part": "p", "center": [0, 0, 0], "size": [2, 2, 2], "rotation": [0, 0, 0, 1],
                  "material": "m", "uvRef": "c"}], "meshes": [],
                 "uvs": {"c": {"north": [0, 0, 1, 1], "south": [0, 0, 1, 1], "east": [0, 0, 1, 1], "west": [0, 0, 1, 1],
                  "up": [0, 0, 1, 1], "down": [0, 0, 1, 1]}},
                 "materials": [{"id": "m", "baseColor": "textures/base.png", "alphaMode": "opaque"}], "sockets": [], "animations": {}}"""));
        return new Figure(x, 0, 0, new Matrix4f(), new ModelGeometry(d), new Pose(d).snapshot(), m -> "a:t.png");
    }

    @Test
    void afterimagesStayWhereTheOwnerWas() throws Exception {
        EffectInstance e = new EffectInstance(parse("{\"type\": \"afterimage\", \"duration\": 1, \"interval\": 0.1, \"life\": 0.35, "
                + "\"color\": [[0, \"#40a0ffff\"], [1, \"#40a0ff00\"]]}"), 7, 0);
        int[] asked = {0};
        for (int i = 0; i <= 60; i++) {
            double t = i / 60.0;
            e.follow(t, new Anchor(t * 10, 0, 0, new Quaternionf(), 1));
            e.leave(t, () -> {
                asked[0]++;
                try {
                    return figure(t * 10);
                } catch (ModelFormatException x) {
                    throw new AssertionError(x);
                }
            });
        }
        assertEquals(10, asked[0], "one copy for every tenth of a second, none at the end");
        Quads q = draw(e, 1, null, new EffectInstance.View(5, 1, 30, new Quaternionf(), 1), Surroundings.EMPTY);
        float[] b = box(q);
        // copies left at 0.7, 0.8 and 0.9 seconds, seen from the front: one side each, and the side that leans away never
        assertEquals(3 * 2 * 4, q.vertices, "front and the side towards the viewer");
        assertEquals(7 - 1 - 5, b[0], 0.2);
        assertEquals(9 + 1 - 5, b[3], 0.2);
        assertTrue(q.colours[0] >>> 24 < q.colours[q.vertices - 1] >>> 24, "the oldest is the faintest");
        double[] bounds = e.bounds();
        assertTrue(bounds[0] <= 6.3 && bounds[3] >= 10 && bounds[4] >= 2);
        e.stop(1);
        e.leave(1.05, () -> {
            throw new AssertionError("nothing new after the end");
        });
        assertTrue(e.isOver(1.5));
        assertThrows(ModelFormatException.class, () -> parse("{\"type\": \"afterimage\", \"duration\": 1, \"interval\": 0.02, \"life\": 1}"));
    }

    /** What the tool's preview has to reproduce. Written with -Dvfx.golden=write, compared otherwise. */
    @Test
    void previewOfTheToolCanRely() throws Exception {
        Path file = Path.of("tools/model_factory/tests/vfx_golden.json");
        String[] layers = {
            "{\"type\": \"emitter\", \"duration\": 1, \"burst\": 3, \"rate\": 9, \"life\": [0.4, 0.9], \"shape\": \"sphere\", \"extent\": [1, 2, 1], "
                + "\"spread\": 40, \"speed\": [1, 3], \"gravity\": 4, \"drag\": 2, \"size\": [[0, 0.3], [1, 0]], \"color\": [[0, \"#ff8040\"], [1, \"#40200080\"]], "
                + "\"spin\": 200, \"blend\": \"translucent\"}",
            "{\"type\": \"emitter\", \"duration\": 1, \"burst\": 5, \"life\": 1, \"shape\": \"ring\", \"motion\": \"outward\", \"speed\": 2, \"particle\": \"sprite\", \"spin\": 90}",
            "{\"type\": \"emitter\", \"duration\": 1, \"rate\": 12, \"life\": 0.6, \"shape\": \"box\", \"motion\": \"inward\", \"space\": \"anchor\", \"particle\": \"sprite\"}",
            "{\"type\": \"trail\", \"duration\": 1, \"life\": 0.3, \"from\": [0, 0.2, 0], \"to\": [0, 1.5, 0], \"width\": [[0, 1], [1, 0]], \"color\": [[0, \"#ffffff\"], [1, \"#4080ff00\"]]}",
            "{\"type\": \"beam\", \"duration\": 1, \"length\": 6, \"width\": {\"keys\": [[0, 0], [0.5, 0.4], [1, 0]], \"ease\": \"smooth\"}, \"taper\": 0.5, \"reach\": [[0, 0], [0.3, 1]]}",
            "{\"type\": \"ring\", \"duration\": 1, \"radius\": [[0, 1], [1, 3]], \"width\": 0.3, \"segments\": 8, \"spin\": 45, \"align\": \"world\", \"offset\": [0, 1, 0]}",
            "{\"type\": \"shockwave\", \"duration\": 1, \"radius\": [[0, 1], [1, 3]], \"height\": 1, \"lean\": 0.4, \"segments\": 6}",
            "{\"type\": \"lightning\", \"duration\": 1, \"length\": 5, \"segments\": 7, \"branches\": 2}"};
        JsonArray all = new JsonArray();
        for (String l : layers) {
            EffectInstance e = new EffectInstance(parse(l), 12345, 0);
            for (int i = 0; i <= 36; i++) {
                double t = i / 60.0;
                e.follow(t, new Anchor(Math.sin(t * 5) * 2, 1 + t, t, new Quaternionf().rotationY((float) t * 2), 1.5f));
            }
            Quads q = draw(e, 0.6, null, new EffectInstance.View(1, 2, 9, new Quaternionf().rotationY(0.3f), 1), Surroundings.EMPTY);
            JsonObject o = new JsonObject();
            o.add("layer", JsonParser.parseString(l));
            JsonArray data = new JsonArray();
            for (int i = 0; i < q.vertices * 5; i++) {
                data.add(Math.round(q.data[i] * 1e4) / 1e4);
            }
            o.add("vertices", data);
            JsonArray colours = new JsonArray();
            for (int i = 0; i < q.vertices; i++) {
                colours.add(Integer.toHexString(q.colours[i]));
            }
            o.add("colours", colours);
            all.add(o);
        }
        if ("write".equals(System.getProperty("vfx.golden"))) {
            Files.writeString(file, all + "\n");
        }
        JsonArray want = JsonParser.parseString(Files.readString(file)).getAsJsonArray();
        assertEquals(want.size(), all.size());
        for (int k = 0; k < want.size(); k++) {
            JsonObject a = want.get(k).getAsJsonObject();
            JsonObject b = all.get(k).getAsJsonObject();
            assertEquals(a.get("colours"), b.get("colours"));
            JsonArray x = a.getAsJsonArray("vertices");
            JsonArray y = b.getAsJsonArray("vertices");
            assertEquals(x.size(), y.size());
            for (int i = 0; i < x.size(); i++) {
                assertEquals(x.get(i).getAsDouble(), y.get(i).getAsDouble(), 2e-3);
            }
        }
    }
}
