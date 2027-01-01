package io.github.kurumimnm.modelengine.engine.vfx;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import io.github.kurumimnm.modelengine.engine.model.Fields;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Common;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Layer;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Motion;
import java.util.ArrayList;
import java.util.List;

/** Reads schemas/model_engine/v1/vfx.schema.json. The limits keep one file from stopping the game. */
public final class EffectParser {
    public static final int SCHEMA_VERSION = 1;
    /** Particles of one layer that may be alive at the same time. */
    public static final int MAX_PARTICLES = 4096;
    /** Copies of a model that one layer may show at the same time. */
    public static final int MAX_COPIES = 32;
    private static final float FAR = 256;

    private EffectParser() {
    }

    public static EffectDefinition parse(String id, JsonElement root) throws ModelFormatException {
        Fields f = new Fields(root, "effect");
        int version = f.whole("schemaVersion", 0, 1000);
        if (version != SCHEMA_VERSION) {
            throw f.error("schemaVersion", version + " is not supported");
        }
        f.text("id", id);
        float fade = f.number("fade", 0.2f, 0, 10);
        JsonArray list = f.array("layers");
        f.finish();
        if (list.isEmpty() || list.size() > 64) {
            throw f.error("layers", "between 1 and 64 are needed");
        }
        List<Layer> layers = new ArrayList<>();
        for (int i = 0; i < list.size(); i++) {
            Fields l = new Fields(list.get(i), "layers[" + i + "]");
            layers.add(layer(l, i));
            l.finish();
        }
        return new EffectDefinition(id, fade, layers);
    }

    private static Layer layer(Fields f, int index) throws ModelFormatException {
        String type = f.text("type");
        String texture = f.text("texture", null);
        if (texture != null && !texture.matches("[a-z0-9_.-]+:[a-z0-9_./-]+[.]png")) {
            throw f.error("texture", "'" + texture + "' is not namespace:path.png");
        }
        Common c = new Common(f.number("start", 0, 0, 600), f.number("duration", 0.001f, 600),
                f.word("blend", "additive", "translucent").equals("additive"), texture,
                f.vector("offset", new float[3], FAR), f.word("align", "anchor", "world").equals("world"),
                f.whole("variation", index, 0, 999));
        return switch (type) {
            case "emitter" -> emitter(f, c);
            case "trail" -> new EffectDefinition.Trail(c, f.vector("from", new float[3], FAR),
                    f.vector("to", new float[] {0, 1, 0}, FAR), f.number("life", 0.01f, 10),
                    Curve.number(f, "width", 1, 0, 16), Curve.colour(f, "color"));
            case "beam" -> new EffectDefinition.Beam(c, aim(f), direction(f), f.number("length", 16, 0.01f, FAR),
                    f.flag("stopAtBlocks", true), Curve.number(f, "reach", 1, 0, 1), Curve.number(f, "width", 0.25f, 0, 64),
                    f.number("taper", 1, 0, 16), Curve.colour(f, "color"), f.number("tile", 1, 0.01f, FAR),
                    f.number("scroll", 0, -100, 100));
            case "ring" -> new EffectDefinition.Ring(c, Curve.number(f, "radius", 1, 0, FAR),
                    Curve.number(f, "width", 0.25f, 0, FAR), Curve.colour(f, "color"), f.whole("segments", 32, 3, 256),
                    f.number("spin", 0, -7200, 7200));
            case "shockwave" -> new EffectDefinition.Shockwave(c, Curve.number(f, "radius", 1, 0, FAR),
                    Curve.number(f, "height", 1, 0, FAR), f.number("lean", 0, -FAR, FAR), Curve.colour(f, "color"),
                    f.whole("segments", 32, 3, 256));
            case "lightning" -> new EffectDefinition.Lightning(c, aim(f), direction(f), f.number("length", 16, 0.01f, FAR),
                    f.flag("stopAtBlocks", true), Curve.number(f, "width", 0.08f, 0, 16), Curve.colour(f, "color"),
                    f.number("jitter", 0.15f, 0, 1), f.whole("segments", 12, 2, 128), f.whole("branches", 2, 0, 32),
                    f.number("rate", 12, 0, 60));
            case "decal" -> new EffectDefinition.Decal(c, Curve.number(f, "size", 1, 0, 128), Curve.colour(f, "color"),
                    f.number("spin", 0, -7200, 7200), f.flag("drape", true), f.number("depth", 2, 0, 16));
            case "afterimage" -> afterimage(f, c);
            case "camera_shake" -> new EffectDefinition.CameraShake(c, Curve.number(f, "strength", 1, 0, 45),
                    f.number("frequency", 12, 0.1f, 60), f.number("radius", 32, 0.1f, FAR));
            case "flash" -> new EffectDefinition.Flash(c, Curve.colour(f, "color"), f.number("radius", 32, 0.1f, FAR));
            default -> throw f.error("type", "'" + type + "' is not known");
        };
    }

    private static Layer afterimage(Fields f, Common c) throws ModelFormatException {
        float interval = f.number("interval", 0.1f, 0.02f, 10);
        float life = f.number("life", 0.4f, 0.01f, 10);
        if (life / interval > MAX_COPIES) {
            throw f.error("interval", "more than " + MAX_COPIES + " copies at the same time");
        }
        return new EffectDefinition.Afterimage(c, interval, life, f.flag("textured", false), Curve.colour(f, "color"));
    }

    private static boolean aim(Fields f) throws ModelFormatException {
        return f.word("aim", "direction", "target").equals("target");
    }

    /** Models look along -Z, and so do their sockets by default. */
    private static float[] direction(Fields f) throws ModelFormatException {
        return unit(f, "direction", new float[] {0, 0, -1});
    }

    private static float[] unit(Fields f, String name, float[] otherwise) throws ModelFormatException {
        float[] d = f.vector(name, otherwise, FAR);
        float n = (float) Math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
        if (n < 1e-6f) {
            throw f.error(name, "must have a length");
        }
        return new float[] {d[0] / n, d[1] / n, d[2] / n};
    }

    private static float[] range(Fields f, String name, float[] otherwise, float min, float max) throws ModelFormatException {
        if (f.has(name) && !f.get(name).isJsonArray()) {
            float v = f.number(name, min, max);
            return new float[] {v, v};
        }
        float[] r = f.vector(name, otherwise, max);
        if (r[0] < min || r[1] < r[0]) {
            throw f.error(name, "must be [smallest, largest], from " + min + " on");
        }
        return r;
    }

    private static Layer emitter(Fields f, Common c) throws ModelFormatException {
        int burst = f.whole("burst", 0, 0, MAX_PARTICLES);
        float rate = f.number("rate", 0, 0, 100000);
        float[] life = range(f, "life", new float[] {1, 1}, 0.01f, 60);
        if (burst == 0 && rate == 0) {
            throw f.error("rate", "neither rate nor burst makes any particle");
        }
        if (burst + rate * Math.min(life[1], c.duration()) > MAX_PARTICLES) {
            throw f.error("rate", "more than " + MAX_PARTICLES + " particles at the same time");
        }
        Motion motion = switch (f.word("motion", "direction", "outward", "inward")) {
            case "outward" -> Motion.OUTWARD;
            case "inward" -> Motion.INWARD;
            default -> Motion.DIRECTION;
        };
        return new EffectDefinition.Emitter(c, f.word("space", "world", "anchor").equals("world"), burst, rate, life,
                f.word("shape", "point", "sphere", "box", "ring"), f.vector("extent", new float[] {1, 1, 1}, FAR), motion,
                unit(f, "direction", new float[] {0, 1, 0}), f.number("spread", 0, 0, 180),
                range(f, "speed", new float[] {1, 1}, 0, 256), f.number("gravity", 0, -100, 100), f.number("drag", 0, 0, 100),
                Curve.number(f, "size", 0.125f, 0, 16), Curve.colour(f, "color"), f.number("spin", 0, 0, 7200),
                f.word("particle", "cube", "sprite").equals("cube"));
    }
}
