package io.github.kurumimnm.modelengine.engine.model;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Bone;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Cuboid;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition.Material;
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
        if (!array(o, "meshes").isEmpty()) {
            throw new ModelFormatException("meshes are not supported yet (stage 5)");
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
        return new ModelDefinition(id, (int) size[0], (int) size[1], bones, cuboids, materials, sockets, animations);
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
