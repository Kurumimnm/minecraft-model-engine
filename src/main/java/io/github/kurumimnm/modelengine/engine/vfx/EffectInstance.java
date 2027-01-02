package io.github.kurumimnm.modelengine.engine.vfx;

import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Afterimage;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Beam;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.CameraShake;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Common;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Decal;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Emitter;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Flash;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Layer;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Lightning;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Ring;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Shockwave;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition.Trail;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.Map;
import java.util.function.Supplier;
import org.joml.Quaternionf;
import org.joml.Vector3d;
import org.joml.Vector3f;
import org.jspecify.annotations.Nullable;

/**
 * One running effect. What it looks like is worked out from the time, the seed and the way of the anchor alone, so
 * everybody sees the same, also after joining in the middle.
 */
public final class EffectInstance {
    /** Where the picture is taken from. {@code particles} from 0 to 1 is how many of them the player wants. */
    public record View(double x, double y, double z, Quaternionf rotation, float particles) {
    }

    private final EffectDefinition definition;
    private final long seed;
    private final double start;
    private final AnchorPath path;
    /** A copy of the owner that a layer left behind. */
    private record Copy(int layer, long number, double time, Figure figure) {
    }

    private final Deque<Copy> copies = new ArrayDeque<>();
    private double stopped = Double.POSITIVE_INFINITY;

    public EffectInstance(EffectDefinition definition, long seed, double start) {
        this(definition, seed, start, new AnchorPath());
    }

    private EffectInstance(EffectDefinition definition, long seed, double start, AnchorPath path) {
        this.definition = definition;
        this.seed = seed;
        this.start = start;
        this.path = path;
    }

    /** The same effect after its file has changed. */
    public EffectInstance with(EffectDefinition changed) {
        EffectInstance e = new EffectInstance(changed, seed, start, path);
        e.stopped = stopped;
        return e;
    }

    /** Interrupts: nothing new appears, and the rest fades. Only the first call counts. */
    public void stop(double time) {
        stopped = Math.min(stopped, time);
    }

    public boolean isOver(double time) {
        return time >= start + definition.length() || time >= stopped + definition.fade();
    }

    /** Tells where the anchor is now. Call before drawing. */
    public void follow(double time, Anchor anchor) {
        path.add(time, anchor, definition.memory());
    }

    /**
     * Leaves copies of the owner where a layer wants them. Call once a frame, after {@link #follow}; {@code figure} is
     * only asked when it is time, and may give null when there is nothing to copy.
     */
    public void leave(double time, Supplier<@Nullable Figure> figure) {
        Figure now = null;
        for (int i = 0; i < definition.layers().size(); i++) {
            if (definition.layers().get(i) instanceof Afterimage a) {
                int layer = i;
                copies.removeIf(c -> c.layer == layer && time - c.time >= a.life());
                double t = time - start - a.common().start();
                long number = (long) Math.floor(t / a.interval());
                if (t < 0 || t >= a.common().duration() || time >= stopped
                        || copies.stream().anyMatch(c -> c.layer == layer && c.number == number)) {
                    continue;
                }
                now = now == null ? figure.get() : now;
                if (now != null) {
                    copies.add(new Copy(layer, number, time, now));
                }
            }
        }
    }

    /** A box in the world that surely holds everything {@link #draw} can add; for leaving out what nobody sees. */
    public double[] bounds() {
        double[] b = path.box(definition.reach());
        copies.forEach(c -> c.figure.grow(b));
        return b;
    }

    private float fading(double time) {
        if (time <= stopped) {
            return 1;
        }
        return definition.fade() <= 0 ? 0 : (float) Math.max(0, 1 - (time - stopped) / definition.fade());
    }

    /** The place of a layer inside its life, or NaN outside. */
    private static float life(Common c, double t) {
        return t >= c.start() && t < c.end() ? (float) ((t - c.start()) / c.duration()) : Float.NaN;
    }

    /** Degrees of shaking felt at a point: yaw, pitch and roll. */
    public void shake(double time, double x, double y, double z, float[] out) {
        for (int i = 0; i < definition.layers().size(); i++) {
            if (definition.layers().get(i) instanceof CameraShake s) {
                float t = life(s.common(), time - start);
                if (!Float.isNaN(t)) {
                    float amount = s.strength().at(t) * near(s.common(), s.radius(), x, y, z) * fading(time);
                    for (int k = 0; k < 3; k++) {
                        out[k] += amount * (k == 2 ? 0.5f : 1) * wave(time * s.frequency(), i * 3 + k);
                    }
                }
            }
        }
    }

    /** The strongest screen tint at a point as ARGB, or 0. */
    public int flash(double time, double x, double y, double z) {
        int best = 0;
        for (Layer l : definition.layers()) {
            if (l instanceof Flash f) {
                float t = life(f.common(), time - start);
                if (!Float.isNaN(t)) {
                    int c = f.colour().colour(t, near(f.common(), f.radius(), x, y, z) * fading(time), 1);
                    best = c >>> 24 > best >>> 24 ? c : best;
                }
            }
        }
        return best;
    }

    private float near(Common c, float radius, double x, double y, double z) {
        if (path.isEmpty()) {
            return 0;
        }
        Vector3d p = path.last().apply(c.offset()[0], c.offset()[1], c.offset()[2]);
        return (float) Math.max(0, 1 - p.distance(x, y, z) / radius);
    }

    /** Smooth noise between -1 and 1. */
    private float wave(double t, int channel) {
        long i = (long) Math.floor(t);
        float s = (float) (t - i);
        s = s * s * (3 - 2 * s);
        float a = random(1000 + channel, i, 0) * 2 - 1;
        return a + (random(1000 + channel, i + 1, 0) * 2 - 1 - a) * s;
    }

    /** From 0 to below 1, always the same for the same arguments. */
    private float random(int layer, long index, int use) {
        long h = seed + layer * 0x9E3779B97F4A7C15L + index * 0xBF58476D1CE4E5B9L + use * 0x94D049BB133111EBL;
        h = (h ^ h >>> 30) * 0xBF58476D1CE4E5B9L;
        h = (h ^ h >>> 27) * 0x94D049BB133111EBL;
        return ((h ^ h >>> 31) >>> 40) / (float) (1 << 24);
    }

    /** Adds everything visible at a time. {@code target} is what layers with that aim point at; without it they rest. */
    public void draw(double time, @Nullable Vector3d target, View view, Surroundings world, Map<Quads.Look, Quads> out) {
        float alpha = fading(time);
        if (path.isEmpty() || alpha <= 0 || isOver(time)) {
            return;
        }
        for (int i = 0; i < definition.layers().size(); i++) {
            Layer l = definition.layers().get(i);
            if (l instanceof CameraShake || l instanceof Flash) {
                continue;
            }
            Common c = l.common();
            if (l instanceof Afterimage a) {
                copies(a, i, time, alpha, view, out);
                continue;
            }
            double t = time - start;
            if (t < c.start() || t >= c.end() + l.tail()) {
                continue;
            }
            Quads q = out.computeIfAbsent(new Quads.Look(c.additive(), c.texture()), k -> new Quads());
            Anchor a = path.last().local(c.offset(), c.upright());
            float life = life(c, t);
            switch (l) {
                case Emitter e -> particles(e, c.variation(), time, alpha, view, q);
                case Trail r -> trail(r, time, alpha, view, q);
                case Beam b -> beam(b, a, life, (float) (t - c.start()), alpha, target, view, world, q);
                case Ring r -> ring(r, a, life, (float) (t - c.start()), alpha, view, q);
                case Shockwave s -> wall(s, a, life, alpha, view, q);
                case Lightning b -> lightning(b, c.variation(), a, life, (float) (t - c.start()), alpha, target, view, world, q);
                case Decal d -> decal(d, i, a, life, (float) (t - c.start()), alpha, view, world, q);
                case Afterimage b -> { }
                case CameraShake s -> { }
                case Flash f -> { }
            }
        }
    }

    private void copies(Afterimage a, int layer, double time, float alpha, View view, Map<Quads.Look, Quads> out) {
        for (Copy c : copies) {
            float age = (float) ((time - c.time) / a.life());
            if (c.layer == layer && age >= 0 && age < 1) {
                c.figure.draw(view, a.colour().colour(age, alpha, 1), texture -> out.computeIfAbsent(
                        new Quads.Look(a.common().additive(), a.textured() ? texture : a.common().texture()), k -> new Quads()));
            }
        }
    }

    private void particles(Emitter e, int layer, double time, float alpha, View view, Quads q) {
        Common c = e.common();
        double begin = start + c.start();
        // times inside the layer in which something visible can have been born
        double newest = Math.min(Math.min(time, stopped) - begin, c.duration());
        double oldest = time - begin - e.life()[1];
        if (oldest <= 0) {
            for (int k = 0; k < e.burst(); k++) {
                particle(e, layer, k, begin, time, alpha, view, q);
            }
        }
        if (e.rate() > 0) {
            for (long k = Math.max(0, (long) Math.floor(oldest * e.rate())); k / (double) e.rate() < newest; k++) {
                particle(e, layer, e.burst() + k, begin + k / (double) e.rate(), time, alpha, view, q);
            }
        }
    }

    private float between(float[] range, int layer, long k, int use) {
        return range[0] + (range[1] - range[0]) * random(layer, k, use);
    }

    /** A direction out of all, evenly. */
    private Vector3f anyDirection(int layer, long k, int use) {
        float y = random(layer, k, use) * 2 - 1;
        double turn = random(layer, k, use + 1) * 2 * Math.PI;
        float r = (float) Math.sqrt(1 - y * y);
        return new Vector3f((float) Math.cos(turn) * r, y, (float) Math.sin(turn) * r);
    }

    private void particle(Emitter e, int layer, long k, double born, double time, float alpha, View view, Quads q) {
        float life = between(e.life(), layer, k, 0);
        float age = (float) (time - born);
        if (age < 0 || age >= life || random(layer, k, 1) >= view.particles()) {
            return;
        }
        Anchor a = e.world() ? path.at(born) : path.last();
        if (a == null) {
            return;
        }
        a = a.local(e.common().offset(), e.common().upright());
        float t = age / life;
        float[] x = e.extent();
        Vector3f p = switch (e.shape()) {
            case "sphere" -> anyDirection(layer, k, 2).mul((float) Math.cbrt(random(layer, k, 4)));
            case "box" -> new Vector3f(random(layer, k, 2) * 2 - 1, random(layer, k, 3) * 2 - 1, random(layer, k, 4) * 2 - 1);
            case "ring" -> {
                double turn = random(layer, k, 2) * 2 * Math.PI;
                yield new Vector3f((float) Math.cos(turn), random(layer, k, 3) * 2 - 1, (float) Math.sin(turn));
            }
            default -> new Vector3f();
        };
        p.mul(x[0], x[1], x[2]);
        // slowed by drag the way is v (1 - e^-dt) / d
        float speed = between(e.speed(), layer, k, 5);
        float way = speed * (e.drag() > 0 ? (float) (1 - Math.exp(-e.drag() * age)) / e.drag() : age);
        switch (e.motion()) {
            // arrives exactly when it dies, faster and faster
            case INWARD -> p.mul(1 - t * t);
            case OUTWARD -> {
                Vector3f d = p.lengthSquared() > 1e-12f ? new Vector3f(p).normalize() : anyDirection(layer, k, 6);
                p.fma(way, d);
            }
            case DIRECTION -> {
                Vector3f d = new Vector3f(e.direction()[0], e.direction()[1], e.direction()[2]);
                if (e.spread() > 0) {
                    float cos = 1 - random(layer, k, 6) * (1 - (float) Math.cos(Math.toRadians(e.spread())));
                    float sin = (float) Math.sqrt(1 - cos * cos);
                    double turn = random(layer, k, 7) * 2 * Math.PI;
                    Vector3f u = side(d);
                    Vector3f w = new Vector3f(d).cross(u);
                    d.mul(cos).fma(sin * (float) Math.cos(turn), u).fma(sin * (float) Math.sin(turn), w);
                }
                p.fma(way, d);
            }
        }
        Vector3d at = a.apply(p.x, p.y, p.z);
        // things fall down in the world, whatever way the anchor is turned
        at.y -= 0.5 * e.gravity() * age * age;
        at.sub(view.x(), view.y(), view.z());
        float half = e.size().at(t) * a.scale() / 2;
        if (half == 0) {
            return;
        }
        if (e.cube()) {
            Quaternionf turn = new Quaternionf(a.rotation());
            if (e.spin() > 0) {
                turn.rotateAxis((float) Math.toRadians(e.spin()) * age, anyDirection(layer, k, 8));
            }
            cube(at, turn, half, e.colour(), t, alpha, e.common().additive(), q);
        } else {
            Quaternionf turn = new Quaternionf(view.rotation());
            turn.rotateZ((float) Math.toRadians(e.spin()) * age * (random(layer, k, 8) < 0.5f ? -1 : 1));
            int argb = e.colour().colour(t, alpha, 1);
            Vector3f r = turn.transform(new Vector3f(half, 0, 0));
            Vector3f u = turn.transform(new Vector3f(0, half, 0));
            q.vertex(at.x - r.x + u.x, at.y - r.y + u.y, at.z - r.z + u.z, 0, 0, argb);
            q.vertex(at.x - r.x - u.x, at.y - r.y - u.y, at.z - r.z - u.z, 0, 1, argb);
            q.vertex(at.x + r.x - u.x, at.y + r.y - u.y, at.z + r.z - u.z, 1, 1, argb);
            q.vertex(at.x + r.x + u.x, at.y + r.y + u.y, at.z + r.z + u.z, 1, 0, argb);
        }
    }

    private static void cube(Vector3d at, Quaternionf turn, float half, Curve colour, float t, float alpha, boolean additive,
                             Quads q) {
        Vector3f[] axes = {turn.transform(new Vector3f(half, 0, 0)), turn.transform(new Vector3f(0, half, 0)),
                turn.transform(new Vector3f(0, 0, half))};
        for (int face = 0; face < 6; face++) {
            Vector3f n = axes[face / 2];
            Vector3f u = axes[(face / 2 + 1) % 3];
            Vector3f v = axes[(face / 2 + 2) % 3];
            float s = face % 2 == 0 ? 1 : -1;
            // the shades of vanilla blocks by where the face looks; light itself has none
            float up = s * n.y / half;
            float shade = additive ? 1 : up > 0 ? 0.7f + 0.3f * up : 0.7f + 0.2f * up;
            int argb = colour.colour(t, alpha, shade);
            for (int i = 0; i < 4; i++) {
                float a = i == 0 || i == 3 ? -1 : 1;
                float b = i < 2 ? -s : s;
                q.vertex(at.x + n.x * s + u.x * a + v.x * b, at.y + n.y * s + u.y * a + v.y * b,
                        at.z + n.z * s + u.z * a + v.z * b, (a + 1) / 2, (b + 1) / 2, argb);
            }
        }
    }

    private static Vector3f side(Vector3f d) {
        // away from the axis that is closest, so the result never vanishes
        return (Math.abs(d.y) < 0.99f ? new Vector3f(0, 1, 0) : new Vector3f(1, 0, 0)).cross(d).normalize();
    }

    private void trail(Trail r, double time, float alpha, View view, Quads q) {
        Common c = r.common();
        double from = Math.max(Math.max(time - r.life(), start + c.start()), path.firstTime());
        double to = Math.min(Math.min(time, start + c.end()), stopped);
        if (to <= from) {
            return;
        }
        int n = (int) Math.clamp((long) Math.ceil((to - from) * 120), 1, 256);
        Vector3d[] last = null;
        int lastColour = 0;
        float lastU = 0;
        for (int i = 0; i <= n; i++) {
            double t = from + (to - from) * i / n;
            Anchor a = path.at(t);
            if (a == null) {
                last = null;
                continue;
            }
            a = a.local(c.offset(), c.upright());
            float age = (float) ((time - t) / r.life());
            // shrinks towards the far edge, which is the tip of a blade
            float w = r.width().at(age);
            float[] f = r.from();
            float[] g = r.to();
            Vector3d[] edge = {a.apply(g[0] + (f[0] - g[0]) * w, g[1] + (f[1] - g[1]) * w, g[2] + (f[2] - g[2]) * w),
                    a.apply(g[0], g[1], g[2])};
            for (Vector3d e : edge) {
                e.sub(view.x(), view.y(), view.z());
            }
            int argb = r.colour().colour(age, alpha, 1);
            if (last != null) {
                q.vertex(last[0].x, last[0].y, last[0].z, lastU, 1, lastColour);
                q.vertex(edge[0].x, edge[0].y, edge[0].z, age, 1, argb);
                q.vertex(edge[1].x, edge[1].y, edge[1].z, age, 0, argb);
                q.vertex(last[1].x, last[1].y, last[1].z, lastU, 0, lastColour);
            }
            last = edge;
            lastColour = argb;
            lastU = age;
        }
    }

    /** Direction in the world and the length of something shot, or null without a target to aim at. */
    private static @Nullable Vector3d shot(Anchor a, boolean toTarget, float[] direction, float length, boolean stop,
                                           @Nullable Vector3d target, Surroundings world) {
        Vector3d d;
        double reach = length * (double) a.scale();
        if (toTarget) {
            if (target == null) {
                return null;
            }
            d = new Vector3d(target).sub(a.x(), a.y(), a.z());
            reach = Math.min(reach, d.length());
        } else {
            d = new Vector3d(a.rotation().transform(new Vector3f(direction[0], direction[1], direction[2])));
        }
        if (d.lengthSquared() < 1e-12) {
            return null;
        }
        d.normalize();
        reach = Math.abs(reach);
        return d.mul(stop ? world.free(a.x(), a.y(), a.z(), d.x, d.y, d.z, reach) : reach);
    }

    private static void beam(Beam b, Anchor a, float life, float seconds, float alpha, @Nullable Vector3d target, View view,
                             Surroundings world, Quads q) {
        Vector3d way = shot(a, b.toTarget(), b.direction(), b.length(), b.stopAtBlocks(), target, world);
        float w = b.width().at(life) * Math.abs(a.scale());
        if (way == null || w == 0) {
            return;
        }
        way.mul(b.reach().at(life));
        Vector3d from = new Vector3d(a.x() - view.x(), a.y() - view.y(), a.z() - view.z());
        rod(from, new Vector3d(from).add(way), w, w * b.taper(), b.colour().colour(life, alpha, 1), b.tile(),
                b.scroll() * seconds, q);
    }

    /** A square rod, closed at both ends. */
    private static void rod(Vector3d a, Vector3d b, float widthA, float widthB, int argb, float tile, float shift, Quads q) {
        tube(new Vector3d[] {a, b}, widthA, widthB, argb, tile, shift, q);
    }

    /** A square rod with bends. Neighbouring pieces share their corners, so nothing overlaps and shines twice. */
    private static void tube(Vector3d[] p, float first, float last, int argb, float tile, float shift, Quads q) {
        int n = p.length - 1;
        Vector3f[] d = new Vector3f[n];
        float whole = 0;
        for (int i = 0; i < n; i++) {
            d[i] = new Vector3f((float) (p[i + 1].x - p[i].x), (float) (p[i + 1].y - p[i].y), (float) (p[i + 1].z - p[i].z));
            float length = d[i].length();
            whole += length;
            if (length < 1e-5f) {
                d[i].set(i > 0 ? d[i - 1] : new Vector3f(0, 1, 0));
            } else {
                d[i].div(length);
            }
        }
        if (whole < 1e-5f) {
            return;
        }
        float[][] corner = {{-1, -1}, {1, -1}, {1, 1}, {-1, 1}};
        Vector3f u = side(d[0]);
        Vector3f lastU = null;
        Vector3f lastV = null;
        float way = 0;
        for (int i = 0; i <= n; i++) {
            Vector3f along = new Vector3f(d[Math.max(0, i - 1)]).add(d[Math.min(n - 1, i)]);
            if (along.lengthSquared() < 1e-6f) {
                along.set(d[Math.min(n - 1, i)]);
            }
            along.normalize();
            // the same side turned as little as possible, so the rod does not twist
            u = new Vector3f(u).fma(-u.dot(along), along);
            u = u.lengthSquared() < 1e-6f ? side(along) : u.normalize();
            Vector3f v = new Vector3f(along).cross(u);
            float before = way;
            way += i == 0 ? 0 : (float) p[i].distance(p[i - 1]);
            float w0 = first + (last - first) * before / whole;
            float w1 = first + (last - first) * way / whole;
            for (int k = 0; i > 0 && k < 4; k++) {
                float[] c = corner[k];
                float[] e = corner[(k + 1) % 4];
                end(p[i - 1], lastU, lastV, c, w0, 0, before / tile - shift, argb, q);
                end(p[i], u, v, c, w1, 0, way / tile - shift, argb, q);
                end(p[i], u, v, e, w1, 1, way / tile - shift, argb, q);
                end(p[i - 1], lastU, lastV, e, w0, 1, before / tile - shift, argb, q);
            }
            for (int k = 0; (i == 0 || i == n) && k < 4; k++) {
                float[] c = corner[i == 0 ? k : 3 - k];
                end(p[i], u, v, c, w1, (c[0] + 1) / 2, (c[1] + 1) / 2, argb, q);
            }
            lastU = u;
            lastV = v;
        }
    }

    private static void end(Vector3d p, Vector3f u, Vector3f v, float[] c, float width, float tu, float tv, int argb, Quads q) {
        float s = c[0] * width / 2;
        float t = c[1] * width / 2;
        q.vertex(p.x + u.x * s + v.x * t, p.y + u.y * s + v.y * t, p.z + u.z * s + v.z * t, tu, tv, argb);
    }

    private static Vector3d around(Anchor a, double turn, float radius, float height, View view) {
        return a.apply((float) Math.cos(turn) * radius, height, (float) Math.sin(turn) * radius)
                .sub(view.x(), view.y(), view.z());
    }

    private static void band(Anchor a, int segments, double spin, float r0, float h0, float r1, float h1, int c0, int c1,
                             View view, Quads q) {
        for (int i = 0; i < segments; i++) {
            double t0 = spin + i * 2 * Math.PI / segments;
            double t1 = spin + (i + 1) * 2 * Math.PI / segments;
            Vector3d p = around(a, t0, r0, h0, view);
            q.vertex(p.x, p.y, p.z, i, 1, c0);
            p = around(a, t1, r0, h0, view);
            q.vertex(p.x, p.y, p.z, i + 1, 1, c0);
            p = around(a, t1, r1, h1, view);
            q.vertex(p.x, p.y, p.z, i + 1, 0, c1);
            p = around(a, t0, r1, h1, view);
            q.vertex(p.x, p.y, p.z, i, 0, c1);
        }
    }

    private static void ring(Ring r, Anchor a, float life, float seconds, float alpha, View view, Quads q) {
        float radius = r.radius().at(life);
        float width = r.width().at(life);
        int argb = r.colour().colour(life, alpha, 1);
        band(a, r.segments(), Math.toRadians(r.spin()) * seconds, Math.max(0, radius - width / 2), 0, radius + width / 2, 0,
                argb, argb, view, q);
    }

    private static void wall(Shockwave s, Anchor a, float life, float alpha, View view, Quads q) {
        float radius = s.radius().at(life);
        float height = s.height().at(life);
        int argb = s.colour().colour(life, alpha, 1);
        band(a, s.segments(), 0, radius, 0, Math.max(0, radius + s.lean() * height), height, argb, argb & 0xFFFFFF, view, q);
    }

    private void lightning(Lightning b, int layer, Anchor a, float life, float seconds, float alpha, @Nullable Vector3d target,
                           View view, Surroundings world, Quads q) {
        Vector3d way = shot(a, b.toTarget(), b.direction(), b.length(), b.stopAtBlocks(), target, world);
        float w = b.width().at(life) * Math.abs(a.scale());
        if (way == null || w == 0) {
            return;
        }
        int argb = b.colour().colour(life, alpha, 1);
        long shape = (long) Math.floor(seconds * b.rate()) * 64;
        Vector3d from = new Vector3d(a.x() - view.x(), a.y() - view.y(), a.z() - view.z());
        Vector3d[] main = bolt(b, layer, shape, from, way, b.segments());
        tube(main, w, w, argb, 1, 0, q);
        for (int i = 1; i <= b.branches(); i++) {
            float at = 0.1f + 0.7f * random(layer, shape + i, 50);
            Vector3d root = main[(int) (at * (main.length - 1))];
            Vector3f d = new Vector3f(way).normalize();
            Vector3f u = side(d);
            Vector3f v = new Vector3f(d).cross(u);
            double turn = random(layer, shape + i, 51) * 2 * Math.PI;
            d.fma((float) Math.cos(turn) * 0.7f, u).fma((float) Math.sin(turn) * 0.7f, v).normalize();
            double length = way.length() * (1 - at) * (0.25 + 0.35 * random(layer, shape + i, 52));
            tube(bolt(b, layer, shape + i, root, new Vector3d(d).mul(length), Math.max(2, b.segments() / 3)), w / 2, 0, argb, 1, 0, q);
        }
    }

    /** A crooked line; it wanders most in the middle and always meets both ends. */
    private Vector3d[] bolt(Lightning b, int layer, long shape, Vector3d from, Vector3d way, int segments) {
        Vector3f d = new Vector3f(way).normalize();
        Vector3f u = side(d);
        Vector3f v = new Vector3f(d).cross(u);
        float reach = (float) way.length() * b.jitter();
        Vector3d[] p = new Vector3d[segments + 1];
        for (int i = 0; i <= segments; i++) {
            float t = i / (float) segments;
            // two sizes of bends: one slow swing and the kinks of single pieces
            float s = 0;
            float r = 0;
            for (int o = 0; o < 2; o++) {
                float x = t * (o == 0 ? 3 : segments);
                int k = (int) x;
                float f = x - k;
                float size = o == 0 ? 0.7f : 1.5f / segments;
                int use = 10 + o * 300;
                s += size * (lerp(random(layer, shape, use + k * 2), random(layer, shape, use + k * 2 + 2), f) * 2 - 1);
                r += size * (lerp(random(layer, shape, use + k * 2 + 1), random(layer, shape, use + k * 2 + 3), f) * 2 - 1);
            }
            float env = reach * Math.min(1, 4 * Math.min(t, 1 - t));
            p[i] = new Vector3d(way).mul(t).add(from).add(u.x * s * env + v.x * r * env, u.y * s * env + v.y * r * env,
                    u.z * s * env + v.z * r * env);
        }
        return p;
    }

    private static float lerp(float a, float b, float t) {
        return a + (b - a) * t;
    }

    private static void decal(Decal d, int layer, Anchor a, float life, float seconds, float alpha, View view, Surroundings world,
                              Quads q) {
        float half = d.size().at(life) / 2;
        int argb = d.colour().colour(life, alpha, 1);
        double turn = Math.toRadians(d.spin()) * seconds;
        if (half == 0) {
            return;
        }
        if (!d.drape()) {
            Anchor r = new Anchor(a.x(), a.y(), a.z(), new Quaternionf(a.rotation()).rotateY((float) -turn), a.scale());
            float[][] corner = {{-1, -1}, {-1, 1}, {1, 1}, {1, -1}};
            for (float[] c : corner) {
                Vector3d p = r.apply(c[0] * half, 0, c[1] * half).sub(view.x(), view.y(), view.z());
                q.vertex(p.x, p.y, p.z, (c[0] + 1) / 2, (c[1] + 1) / 2, argb);
            }
            return;
        }
        // on the ground only the heading of the anchor matters
        Vector3f heading = a.rotation().transform(new Vector3f(1, 0, 0));
        double yaw = Math.atan2(heading.z, heading.x) + turn;
        double cos = Math.cos(yaw);
        double sin = Math.sin(yaw);
        double size = half * Math.abs(a.scale());
        double box = size * (Math.abs(cos) + Math.abs(sin));
        // decals above one another must not fight for the same depth
        double lift = 0.01 + 0.002 * layer;
        world.tops(a.x() - box, a.z() - box, a.x() + box, a.z() + box, a.y() - d.depth(), a.y() + d.depth(), (x0, z0, x1, z1, y) -> {
            double[][] world2 = {{x0, z0}, {x0, z1}, {x1, z1}, {x1, z0}};
            double[] poly = new double[8];
            for (int i = 0; i < 4; i++) {
                double dx = world2[i][0] - a.x();
                double dz = world2[i][1] - a.z();
                poly[i * 2] = (dx * cos + dz * sin) / size;
                poly[i * 2 + 1] = (dz * cos - dx * sin) / size;
            }
            for (int axis = 0; axis < 2; axis++) {
                poly = clip(clip(poly, axis, 1), axis, -1);
            }
            int n = poly.length / 2;
            for (int i = 1; i + 1 < n; i += 2) {
                int[] use = {0, i, i + 1, Math.min(i + 2, n - 1)};
                for (int k : use) {
                    double u = poly[k * 2];
                    double v = poly[k * 2 + 1];
                    q.vertex(a.x() + (u * cos - v * sin) * size - view.x(), y + lift - view.y(),
                            a.z() + (u * sin + v * cos) * size - view.z(), (float) (u + 1) / 2, (float) (v + 1) / 2, argb);
                }
            }
        });
    }

    /** Cuts a convex polygon to {@code sign * p[axis] <= 1}. */
    private static double[] clip(double[] p, int axis, int sign) {
        double[] out = new double[p.length + 4];
        int n = 0;
        for (int i = 0; i < p.length; i += 2) {
            int j = (i + 2) % p.length;
            double a = 1 - sign * p[i + axis];
            double b = 1 - sign * p[j + axis];
            if (a >= 0) {
                out[n++] = p[i];
                out[n++] = p[i + 1];
            }
            if (a >= 0 != b >= 0) {
                double t = a / (a - b);
                out[n++] = p[i] + (p[j] - p[i]) * t;
                out[n++] = p[i + 1] + (p[j + 1] - p[i + 1]) * t;
            }
        }
        return java.util.Arrays.copyOf(out, n);
    }
}
