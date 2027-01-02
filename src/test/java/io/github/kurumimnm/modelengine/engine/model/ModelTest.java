package io.github.kurumimnm.modelengine.engine.model;

import static org.junit.jupiter.api.Assertions.*;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.util.function.Consumer;
import java.util.stream.Stream;
import org.joml.Matrix4f;
import org.joml.Quaternionf;
import org.joml.Vector3f;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

class ModelTest {
    private static JsonObject sample() {
        return JsonParser.parseString("""
                {"schemaVersion":1,"id":"example:t","unit":"block","textureSize":[32,16],
                 "bones":[{"id":"tip","parent":"base","translation":[0,1,0],"rotation":[0,0,0,1],"scale":[1,1,1]},
                          {"id":"base","parent":null,"translation":[1,0,0],"rotation":[0,0.70710678,0,0.70710678],"scale":[1,1,1]}],
                 "cuboids":[{"id":"a","bone":"tip","part":"p","center":[0,0,-1],"size":[1,2,3],"rotation":[0,0,0,1],"material":"m","uvRef":"a"}],
                 "meshes":[],"uvs":{"a":{"north":[0,0,8,16],"south":null,"east":[8,0,16,16],"west":[0,0,8,16],"up":[0,0,8,16],"down":[0,0,8,16]}},
                 "materials":[{"id":"m","baseColor":"textures/base.png","alphaMode":"cutout"}],
                 "sockets":[{"id":"s","bone":"tip","translation":[0,0,-2]}],"animations":{}}
                """).getAsJsonObject();
    }

    private static void near(float x, float y, float z, Vector3f v) {
        assertTrue(v.distance(x, y, z) < 1e-5f, () -> v + " is not " + x + " " + y + " " + z);
    }

    @Test
    void bonesAreSortedAndTransformsChain() throws Exception {
        ModelDefinition d = ModelParser.parse(sample());
        assertEquals("base", d.bones().get(0).name());
        assertEquals(0, d.bones().get(1).parent());
        Pose p = new Pose(d);
        // base turns 90 degrees about Y (−Z becomes −X) and sits at x = 1, tip is one block higher
        near(-1, 1, 0, p.socket(d.socket("s"), new Matrix4f()).transformPosition(new Vector3f()));
        p.rotation[1].rotateX((float) Math.PI / 2);     // tip looks up now: −Z becomes +Y
        p.update();
        near(1, 3, 0, p.socket(d.socket("s"), new Matrix4f()).transformPosition(new Vector3f()));
        p.reset();
        p.update();
        near(-1, 1, 0, p.socket(d.socket("s"), new Matrix4f()).transformPosition(new Vector3f()));
    }

    @Test
    void geometrySkipsHiddenSidesAndIsCounterClockwise() throws Exception {
        ModelGeometry g = new ModelGeometry(ModelParser.parse(sample()));
        assertEquals(5, g.quadCount());
        for (ModelGeometry.Batch b : g.batches()) {
            for (int q = 0; q < b.quads; q++) {
                Vector3f[] c = new Vector3f[4];
                for (int i = 0; i < 4; i++) {
                    c[i] = new Vector3f(b.corners[q * 20 + i * 5], b.corners[q * 20 + i * 5 + 1], b.corners[q * 20 + i * 5 + 2]);
                }
                Vector3f n = c[1].sub(c[0], new Vector3f()).cross(c[2].sub(c[0], new Vector3f())).normalize();
                near(b.normals[q * 3], b.normals[q * 3 + 1], b.normals[q * 3 + 2], n);
            }
        }
        // north: top left corner of the picture is at +X +Y when seen from −Z
        float[] k = g.batches().getFirst().corners;
        assertArrayEquals(new float[] {0.5f, 1, -2.5f, 0, 0}, java.util.Arrays.copyOf(k, 5), 1e-6f);
        assertArrayEquals(new float[] {-0.5f, -1, -2.5f, 0.25f, 1}, java.util.Arrays.copyOfRange(k, 10, 15), 1e-6f);
    }

    @Test
    void boundsFollowThePoseAndIncludeHiddenSides() throws Exception {
        ModelDefinition d = ModelParser.parse(sample());
        ModelGeometry g = new ModelGeometry(d);
        Pose p = new Pose(d);
        float[] b = g.bounds(p.snapshot(), new Matrix4f().scale(2));
        assertArrayEquals(new float[] {-3, 0, -1, 3, 4, 1}, b, 1e-5f);
        p.scale[0].set(3);
        p.update();
        assertArrayEquals(new float[] {-6.5f, 0, -1.5f, 2.5f, 6, 1.5f}, g.bounds(p.snapshot(), new Matrix4f()), 1e-4f);
    }

    @Test
    void snapshotDoesNotFollowLaterChanges() throws Exception {
        Pose p = new Pose(ModelParser.parse(sample()));
        Matrix4f[] s = p.snapshot();
        Matrix4f before = new Matrix4f(s[1]);
        p.rotation[0].set(new Quaternionf());
        p.update();
        assertEquals(before, s[1]);
        assertNotEquals(p.matrix(1), s[1]);
    }

    static Stream<Arguments> broken() {
        return Stream.of(
                bad("future version", o -> o.addProperty("schemaVersion", 2)),
                bad("missing field", o -> o.remove("bones")),
                bad("wrong type", o -> o.addProperty("bones", "x")),
                bad("wrong unit", o -> o.addProperty("unit", "pixel")),
                bad("empty mesh", o -> o.getAsJsonArray("meshes").add(new JsonObject())),
                bad("mesh index", o -> mesh(o).add("indices", JsonParser.parseString("[0,1,3]"))),
                bad("mesh weights", o -> mesh(o).add("weights", JsonParser.parseString("[[1],[0.4],[1]]"))),
                bad("mesh joint", o -> mesh(o).add("joints", JsonParser.parseString("[[0],[1],[0]]"))),
                bad("mesh bone", o -> mesh(o).add("bones", JsonParser.parseString("[\"nope\"]"))),
                bad("mesh uv", o -> mesh(o).add("uvs", JsonParser.parseString("[[0,0],[99,0],[0,1]]"))),
                bad("mesh count", o -> mesh(o).getAsJsonArray("normals").remove(0)),
                bad("cycle", o -> bone(o, 1).addProperty("parent", "tip")),
                bad("unknown parent", o -> bone(o, 0).addProperty("parent", "nope")),
                bad("double bone", o -> o.getAsJsonArray("bones").add(bone(o, 0).deepCopy())),
                bad("mirrored rest pose", o -> bone(o, 0).add("scale", JsonParser.parseString("[-1,1,1]"))),
                bad("no bones", o -> o.add("bones", JsonParser.parseString("[]"))),
                bad("double cuboid", o -> o.getAsJsonArray("cuboids").add(cuboid(o).deepCopy())),
                bad("unknown bone", o -> cuboid(o).addProperty("bone", "nope")),
                bad("unknown material", o -> cuboid(o).addProperty("material", "nope")),
                bad("unknown uv", o -> cuboid(o).addProperty("uvRef", "nope")),
                bad("flat", o -> cuboid(o).add("size", JsonParser.parseString("[1,0,1]"))),
                bad("nan", o -> cuboid(o).add("center", JsonParser.parseString("[\"NaN\",0,0]"))),
                bad("far away", o -> cuboid(o).add("center", JsonParser.parseString("[1e9,0,0]"))),
                bad("short vector", o -> cuboid(o).add("center", JsonParser.parseString("[1,0]"))),
                bad("quaternion", o -> cuboid(o).add("rotation", JsonParser.parseString("[0,0,0,0]"))),
                bad("uv range", o -> o.getAsJsonObject("uvs").getAsJsonObject("a").add("north", JsonParser.parseString("[0,0,33,1]"))),
                bad("alpha mode", o -> material(o).addProperty("alphaMode", "shiny")),
                bad("path up", o -> material(o).addProperty("baseColor", "a/../../b.png")),
                bad("path absolute", o -> material(o).addProperty("baseColor", "/b.png")),
                bad("path namespace", o -> material(o).addProperty("baseColor", "minecraft:b.png")));
    }

    private static JsonObject mesh(JsonObject o) {
        JsonObject m = JsonParser.parseString("""
                {"id":"c","part":"c","material":"m","bones":["tip"],"positions":[[0,0,0],[1,0,0],[0,1,0]],
                 "normals":[[0,0,1],[0,0,1],[0,0,1]],"uvs":[[0,0],[8,0],[0,8]],"indices":[0,1,2],
                 "joints":[[0],[0],[0]],"weights":[[1],[1],[1]]}""").getAsJsonObject();
        o.getAsJsonArray("meshes").add(m);
        return m;
    }

    @Test
    void acceptsAMesh() throws Exception {
        JsonObject o = sample();
        mesh(o);
        ModelDefinition d = ModelParser.parse(o);
        assertEquals(1, d.meshes().getFirst().joints()[0]);     // "tip" comes second after sorting
        assertEquals(0.25f, d.meshes().getFirst().uvs()[2]);
    }

    @Test
    void levelOfDetailGoesBySizeWithoutFlicker() throws Exception {
        JsonObject o = sample();
        assertEquals(0, ModelParser.parse(o).level(1, 0));
        o.add("lods", JsonParser.parseString("[{\"model\":\"lod1\",\"pixels\":100},{\"model\":\"lod2\",\"pixels\":40}]"));
        ModelDefinition d = ModelParser.parse(o);
        assertEquals(0, d.level(100, 0));
        assertEquals(1, d.level(99, 0));
        assertEquals(1, d.level(105, 1));
        assertEquals(0, d.level(111, 1));
        assertEquals(2, d.level(43, 2));
        assertEquals(1, d.level(43, 1));
        assertEquals(0, d.level(500, 2));
        o.getAsJsonArray("lods").remove(0);
        o.getAsJsonArray("lods").add(JsonParser.parseString("{\"model\":\"x\",\"pixels\":60}"));
        assertThrows(ModelFormatException.class, () -> ModelParser.parse(o));
    }

    private static Arguments bad(String name, Consumer<JsonObject> change) {
        return Arguments.of(name, change);
    }

    private static JsonObject bone(JsonObject o, int i) {
        return o.getAsJsonArray("bones").get(i).getAsJsonObject();
    }

    private static JsonObject cuboid(JsonObject o) {
        return o.getAsJsonArray("cuboids").get(0).getAsJsonObject();
    }

    private static JsonObject material(JsonObject o) {
        return o.getAsJsonArray("materials").get(0).getAsJsonObject();
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("broken")
    void refuses(String name, Consumer<JsonObject> change) {
        JsonObject o = sample();
        change.accept(o);
        assertThrows(ModelFormatException.class, () -> ModelParser.parse(o));
    }

    @Test
    void weakGlowLetsTheLitColourThrough() {
        int base = 0xFF82D7EB;
        assertEquals(0xFF82D7EB, Glow.over(base, base), "full glow is the colour itself");
        int half = Glow.over(base, 0xFF416C76);
        assertEquals(128, half >>> 24, 1);
        for (int s = 0; s <= 16; s += 8) {
            assertEquals(base >> s & 255, half >> s & 255, 2);
        }
        assertEquals(0, Glow.over(base, 0xFF000000) >>> 24, "no glow hides nothing");
        assertEquals(0, Glow.over(base, 0) >>> 24);
        assertEquals(0xFF19CCFF, Glow.over(0xFF0D8099, 0xFF19CCFF), "light of another colour than the surface stays as it is");
    }
}
