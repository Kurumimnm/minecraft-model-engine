package io.github.kurumimnm.modelengine.engine.model;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import java.util.HashSet;
import java.util.Set;

/** Strict access to one json object: wrong types, numbers out of range and unknown names are errors. */
public final class Fields {
    private final JsonObject object;
    private final String where;
    private final Set<String> read = new HashSet<>();

    public Fields(JsonElement e, String where) throws ModelFormatException {
        if (e == null || !e.isJsonObject()) {
            throw new ModelFormatException(where + ": an object is needed");
        }
        this.object = e.getAsJsonObject();
        this.where = where;
    }

    public String where(String name) {
        return where + "." + name;
    }

    public ModelFormatException error(String name, String problem) {
        return new ModelFormatException(where(name) + ": " + problem);
    }

    public boolean has(String name) {
        return object.has(name);
    }

    public JsonElement get(String name) throws ModelFormatException {
        read.add(name);
        JsonElement e = object.get(name);
        if (e == null) {
            throw error(name, "is missing");
        }
        return e;
    }

    public JsonArray array(String name) throws ModelFormatException {
        if (!get(name).isJsonArray()) {
            throw error(name, "a list is needed");
        }
        return object.getAsJsonArray(name);
    }

    public String text(String name) throws ModelFormatException {
        JsonElement e = get(name);
        if (!e.isJsonPrimitive() || !e.getAsJsonPrimitive().isString()) {
            throw error(name, "text is needed");
        }
        return e.getAsString();
    }

    public String text(String name, String otherwise) throws ModelFormatException {
        return has(name) ? text(name) : otherwise;
    }

    /** One of the given words; the first is the default. */
    public String word(String name, String... allowed) throws ModelFormatException {
        String v = text(name, allowed[0]);
        for (String a : allowed) {
            if (a.equals(v)) {
                return v;
            }
        }
        throw error(name, "'" + v + "' is not one of " + String.join(", ", allowed));
    }

    public boolean flag(String name, boolean otherwise) throws ModelFormatException {
        if (!has(name)) {
            return otherwise;
        }
        JsonElement e = get(name);
        if (!e.isJsonPrimitive() || !e.getAsJsonPrimitive().isBoolean()) {
            throw error(name, "true or false is needed");
        }
        return e.getAsBoolean();
    }

    public float number(String name, float min, float max) throws ModelFormatException {
        return number(get(name), where(name), min, max);
    }

    public float number(String name, float otherwise, float min, float max) throws ModelFormatException {
        return has(name) ? number(name, min, max) : otherwise;
    }

    public int whole(String name, int min, int max) throws ModelFormatException {
        float v = number(name, min, max);
        if (v != Math.rint(v)) {
            throw error(name, "a whole number is needed");
        }
        return (int) v;
    }

    public int whole(String name, int otherwise, int min, int max) throws ModelFormatException {
        return has(name) ? whole(name, min, max) : otherwise;
    }

    public float[] vector(String name, float[] otherwise, float limit) throws ModelFormatException {
        if (!has(name)) {
            return otherwise;
        }
        JsonArray a = array(name);
        if (a.size() != otherwise.length) {
            throw error(name, otherwise.length + " numbers are needed");
        }
        float[] v = new float[otherwise.length];
        for (int i = 0; i < v.length; i++) {
            v[i] = number(a.get(i), where(name), -limit, limit);
        }
        return v;
    }

    public static float number(JsonElement e, String where, float min, float max) throws ModelFormatException {
        if (!e.isJsonPrimitive() || !e.getAsJsonPrimitive().isNumber()) {
            throw new ModelFormatException(where + ": a number is needed");
        }
        float v = e.getAsFloat();
        if (!(v >= min && v <= max)) {
            throw new ModelFormatException(where + ": " + v + " is not between " + min + " and " + max);
        }
        return v;
    }

    /** Call when everything known has been read. */
    public void finish() throws ModelFormatException {
        for (String k : object.keySet()) {
            if (!read.contains(k)) {
                throw error(k, "is not known");
            }
        }
    }
}
