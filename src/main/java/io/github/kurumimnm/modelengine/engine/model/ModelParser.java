package io.github.kurumimnm.modelengine.engine.model;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Bone;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Cuboid;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Material;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Mesh;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Socket;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;
import org.joml.Quaternionf;
import org.joml.Vector3f;
import org.jspecify.annotations.Nullable;

/** Reads model.json (schemas/model_engine/v1) and checks everything the renderer relies on. */
public final class ModelParser {
    public static final int SCHEMA_VERSION = 1;
    /** Coordinates beyond this lose too much float precision, and are a scale mistake anyway. */
    private static final float MAX_COORDINATE = 8192;
    private static final Pattern PATH = Pattern.compile("[a-z0-9_.-]+(/[a-z0-9_.-]+)*");

    private ModelParser() {
    }

    public static ModelDefinition parse(JsonElement root) throws ModelFormatException {
        try {
            return read(root.getAsJsonObject());
        } catch (IllegalStateException | ClassCastException | NumberFormatException | UnsupportedOperationException e) {
            throw new ModelFormatException("wrong value type: " + e.getMessage());
        }
    }

    private static ModelDefinition read(JsonObject o) throws ModelFormatException {
        int version = get(o, "schemaVersion", "model").getAsInt();
        if (version != SCHEMA_VERSION) {
            throw new ModelFormatException("schemaVersion " + version + " is not supported, expected " + SCHEMA_VERSION);
        }
        String id = get(o, "id", "model").getAsString();
        if (!"block".equals(get(o, "unit", "model").getAsString())) {
            throw new ModelFormatException("unit must be 'block'");
        }
        float[] size = floats(get(o, "textureSize", "model"), 2, "textureSize");
        if (size[0] < 1 || size[1] < 1) {
            throw new ModelFormatException("textureSize must be positive");
        }
        Map<String, Integer> boneIndex = new HashMap<>();
        List<Bone> bones = bones(array(o, "bones"), boneIndex);

        List<Material> materials = new ArrayList<>();
        Map<String, Integer> materialIndex = new HashMap<>();
        for (JsonElement e : array(o, "materials")) {
            JsonObject m = e.getAsJsonObject();
            String name = unique(m, "material", materialIndex, materials.size());
            AlphaMode alpha;
            try {
                alpha = AlphaMode.valueOf(get(m, "alphaMode", name).getAsString().toUpperCase(Locale.ROOT));
            } catch (IllegalArgumentException x) {
                throw new ModelFormatException("material '" + name + "': unknown alphaMode");
            }
            materials.add(new Material(name, path(get(m, "baseColor", name).getAsString()),
                    m.has("emissive") ? path(m.get("emissive").getAsString()) : null, alpha));
        }

        JsonObject uvs = get(o, "uvs", "model").getAsJsonObject();
        List<Cuboid> cuboids = new ArrayList<>();
        Map<String, Integer> names = new HashMap<>();
        for (JsonElement e : array(o, "cuboids")) {
            JsonObject c = e.getAsJsonObject();
            String name = unique(c, "cuboid", names, cuboids.size());
            Vector3f extent = vector(c, "size", name);
            if (extent.x <= 0 || extent.y <= 0 || extent.z <= 0) {
                throw new ModelFormatException("cuboid '" + name + "': size must be positive");
            }
            String ref = get(c, "uvRef", name).getAsString();
            if (!uvs.has(ref)) {
                throw new ModelFormatException("cuboid '" + name + "': unknown uvRef '" + ref + "'");
            }
            cuboids.add(new Cuboid(name, lookup(c, "bone", boneIndex, name), lookup(c, "material", materialIndex, name),
                    vector(c, "center", name), extent, rotation(c, name),
                    uv(uvs.getAsJsonObject(ref), size, "uv '" + ref + "'")));
        }

        List<Mesh> meshes = new ArrayList<>();
        Map<String, Integer> meshNames = new HashMap<>();
        for (JsonElement e : array(o, "meshes")) {
            JsonObject m = e.getAsJsonObject();
            meshes.add(mesh(unique(m, "mesh", meshNames, meshes.size()), m, boneIndex, materialIndex, size));
        }

        List<Socket> sockets = new ArrayList<>();
        Map<String, Integer> socketNames = new HashMap<>();
        for (JsonElement e : array(o, "sockets")) {
            JsonObject s = e.getAsJsonObject();
            String name = unique(s, "socket", socketNames, sockets.size());
            sockets.add(new Socket(name, lookup(s, "bone", boneIndex, name), vector(s, "translation", name),
                    s.has("rotation") ? rotation(s, name) : new Quaternionf()));
        }
        Map<String, String> animations = new LinkedHashMap<>();
        for (Map.Entry<String, JsonElement> e : get(o, "animations", "model").getAsJsonObject().entrySet()) {
            animations.put(e.getKey(), path(e.getValue().getAsString()));
        }
        List<ModelDefinition.Lod> lods = new ArrayList<>();
        for (JsonElement e : o.has("lods") ? array(o, "lods") : new JsonArray()) {
            JsonObject l = e.getAsJsonObject();
            float pixels = get(l, "pixels", "lods").getAsFloat();
            if (!(pixels > 0) || !lods.isEmpty() && pixels >= lods.getLast().pixels()) {
                throw new ModelFormatException("lods: pixels must be positive and get smaller");
            }
            lods.add(new ModelDefinition.Lod(path(get(l, "model", "lods").getAsString()), pixels));
        }
        return new ModelDefinition(id, (int) size[0], (int) size[1], bones, cuboids, meshes, materials, sockets,
                animations, lods);
    }

    /** Sorts bones so parents come first, which also finds cycles and unknown parents. */
    private static List<Bone> bones(JsonArray source, Map<String, Integer> index) throws ModelFormatException {
        Map<String, JsonObject> open = new LinkedHashMap<>();
        for (JsonElement e : source) {
            JsonObject b = e.getAsJsonObject();
            String name = get(b, "id", "bone").getAsString();
            if (open.put(name, b) != null) {
                throw new ModelFormatException("bone '" + name + "' is defined twice");
            }
        }
        if (open.isEmpty()) {
            throw new ModelFormatException("a model needs at least one bone");
        }
        List<Bone> out = new ArrayList<>();
        while (!open.isEmpty()) {
            int before = out.size();
            for (var it = open.entrySet().iterator(); it.hasNext(); ) {
                Map.Entry<String, JsonObject> e = it.next();
                JsonElement p = get(e.getValue(), "parent", e.getKey());
                if (!p.isJsonNull() && !index.containsKey(p.getAsString())) {
                    continue;
                }
                Vector3f scale = vector(e.getValue(), "scale", e.getKey());
                if (scale.x <= 0 || scale.y <= 0 || scale.z <= 0) {
                    throw new ModelFormatException("bone '" + e.getKey() + "': scale must be positive");
                }
                index.put(e.getKey(), out.size());
                out.add(new Bone(e.getKey(), p.isJsonNull() ? -1 : index.get(p.getAsString()),
                        vector(e.getValue(), "translation", e.getKey()), rotation(e.getValue(), e.getKey()),
                        scale));
                it.remove();
            }
            if (out.size() == before) {
                throw new ModelFormatException("bones " + open.keySet() + " have an unknown parent or form a cycle");
            }
        }
        return out;
    }

    private static Mesh mesh(String name, JsonObject m, Map<String, Integer> bones, Map<String, Integer> materials,
                             float[] textureSize) throws ModelFormatException {
        JsonArray names = array(m, "bones");
        int[] bone = new int[names.size()];
        for (int i = 0; i < bone.length; i++) {
            Integer b = bones.get(names.get(i).getAsString());
            if (b == null) {
                throw new ModelFormatException("mesh '" + name + "': unknown bone '" + names.get(i).getAsString() + "'");
            }
            bone[i] = b;
        }
        JsonArray weights = array(m, "weights");
        JsonArray joints = array(m, "joints");
        int n = weights.size();
        int influences = n == 0 ? 0 : weights.get(0).getAsJsonArray().size();
        if (influences < 1 || influences > 4) {
            throw new ModelFormatException("mesh '" + name + "': a vertex needs 1 to 4 weights");
        }
        float[] positions = rows(array(m, "positions"), n, 3, MAX_COORDINATE, name + ".positions");
        float[] normals = rows(array(m, "normals"), n, 3, 2, name + ".normals");
        float[] uvs = rows(array(m, "uvs"), n, 2, 65536, name + ".uvs");
        for (int i = 0; i < uvs.length; i++) {
            if (uvs[i] < 0 || uvs[i] > textureSize[i % 2]) {
                throw new ModelFormatException("mesh '" + name + "': uv lies outside the texture");
            }
            uvs[i] /= textureSize[i % 2];
        }
        float[] w = rows(weights, n, influences, 1.001f, name + ".weights");
        float[] j = rows(joints, n, influences, bone.length, name + ".joints");
        int[] joint = new int[j.length];
        for (int v = 0; v < n; v++) {
            float sum = 0;
            for (int k = v * influences; k < (v + 1) * influences; k++) {
                if (w[k] < 0 || j[k] < 0 || j[k] >= bone.length || j[k] != (int) j[k]) {
                    throw new ModelFormatException("mesh '" + name + "': weight or joint out of range");
                }
                joint[k] = bone[(int) j[k]];
                sum += w[k];
            }
            if (Math.abs(sum - 1) > 1e-3f) {
                throw new ModelFormatException("mesh '" + name + "': weights must sum to 1");
            }
        }
        JsonArray source = array(m, "indices");
        int[] indices = new int[source.size()];
        if (indices.length == 0 || indices.length % 3 != 0) {
            throw new ModelFormatException("mesh '" + name + "': indices must form triangles");
        }
        for (int i = 0; i < indices.length; i++) {
            indices[i] = source.get(i).getAsInt();
            if (indices[i] < 0 || indices[i] >= n) {
                throw new ModelFormatException("mesh '" + name + "': index out of range");
            }
        }
        return new Mesh(name, lookup(m, "material", materials, name), influences, positions, normals, uvs, indices,
                joint, w);
    }

    private static float[] rows(JsonArray a, int count, int width, float limit, String where) throws ModelFormatException {
        if (a.size() != count) {
            throw new ModelFormatException(where + ": expected " + count + " entries");
        }
        float[] out = new float[count * width];
        for (int i = 0; i < count; i++) {
            float[] v = floats(a.get(i), width, where);
            for (int k = 0; k < width; k++) {
                if (Math.abs(v[k]) > limit) {
                    throw new ModelFormatException(where + " is out of range");
                }
                out[i * width + k] = v[k];
            }
        }
        return out;
    }

    private static float[][] uv(JsonObject faces, float[] size, String where) throws ModelFormatException {
        float[][] out = new float[Face.values().length][];
        for (Face f : Face.values()) {
            JsonElement r = get(faces, f.name().toLowerCase(Locale.ROOT), where);
            if (r.isJsonNull()) {
                continue;
            }
            float[] uv = floats(r, 4, where);
            for (int i = 0; i < 4; i++) {
                if (uv[i] < 0 || uv[i] > size[i % 2]) {
                    throw new ModelFormatException(where + " lies outside the texture");
                }
                uv[i] /= size[i % 2];
            }
            out[f.ordinal()] = uv;
        }
        return out;
    }

    private static JsonElement get(JsonObject o, String key, String where) throws ModelFormatException {
        JsonElement e = o.get(key);
        if (e == null) {
            throw new ModelFormatException(where + ": '" + key + "' is missing");
        }
        return e;
    }

    private static JsonArray array(JsonObject o, String key) throws ModelFormatException {
        return get(o, key, "model").getAsJsonArray();
    }

    private static String unique(JsonObject o, String kind, Map<String, Integer> names, int index)
            throws ModelFormatException {
        String name = get(o, "id", kind).getAsString();
        if (names.put(name, index) != null) {
            throw new ModelFormatException(kind + " '" + name + "' is defined twice");
        }
        return name;
    }

    private static int lookup(JsonObject o, String key, Map<String, Integer> names, String where)
            throws ModelFormatException {
        String name = get(o, key, where).getAsString();
        Integer i = names.get(name);
        if (i == null) {
            throw new ModelFormatException("'" + where + "': unknown " + key + " '" + name + "'");
        }
        return i;
    }

    private static float[] floats(JsonElement e, int count, String where) throws ModelFormatException {
        JsonArray a = e.getAsJsonArray();
        if (a.size() != count) {
            throw new ModelFormatException(where + ": expected " + count + " numbers");
        }
        float[] out = new float[count];
        for (int i = 0; i < count; i++) {
            out[i] = a.get(i).getAsFloat();
            if (!Float.isFinite(out[i])) {
                throw new ModelFormatException(where + ": number is not finite");
            }
        }
        return out;
    }

    private static Vector3f vector(JsonObject o, String key, String where) throws ModelFormatException {
        float[] v = floats(get(o, key, where), 3, where + "." + key);
        for (float f : v) {
            if (Math.abs(f) > MAX_COORDINATE) {
                throw new ModelFormatException(where + "." + key + " is out of range");
            }
        }
        return new Vector3f(v);
    }

    private static Quaternionf rotation(JsonObject o, String where) throws ModelFormatException {
        float[] q = floats(get(o, "rotation", where), 4, where + ".rotation");
        Quaternionf r = new Quaternionf(q[0], q[1], q[2], q[3]);
        if (Math.abs(r.lengthSquared() - 1) > 1e-3f) {
            throw new ModelFormatException(where + ".rotation is not a unit quaternion");
        }
        return r.normalize();
    }

    /** Relative path inside the model folder; nothing that could point elsewhere. */
    static String path(@Nullable String p) throws ModelFormatException {
        if (p == null || !PATH.matcher(p).matches() || List.of(p.split("/")).contains("..")) {
            throw new ModelFormatException("path is not allowed: " + p);
        }
        return p;
    }
}
