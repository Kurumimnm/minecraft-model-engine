package io.github.kurumimnm.modelengine.engine.vfx;

import java.util.List;
import org.jspecify.annotations.Nullable;

/**
 * A visual effect as data: layers that start and end on their own. Seconds and blocks. Only ever a picture; nothing
 * here can hurt, move or detect anything.
 *
 * @param fade seconds the effect takes to vanish when it is interrupted
 */
public record EffectDefinition(String id, float fade, List<Layer> layers) {
    /**
     * What every layer has. {@code upright} ignores the rotation of the anchor, so circles stay level. Layers with the
     * same {@code variation} make the same random choices, such as a bolt and the glow around it.
     */
    public record Common(float start, float duration, boolean additive, @Nullable String texture, float[] offset,
                         boolean upright, int variation) {
        float end() {
            return start + duration;
        }
    }

    public sealed interface Layer {
        Common common();

        /** How long something may stay visible after the layer itself has ended. */
        default float tail() {
            return 0;
        }
    }

    public enum Motion {
        DIRECTION, OUTWARD, INWARD
    }

    /** @param world particles stay where they were born instead of moving along with the anchor */
    public record Emitter(Common common, boolean world, int burst, float rate, float[] life, String shape, float[] extent,
                          Motion motion, float[] direction, float spread, float[] speed, float gravity, float drag,
                          Curve size, Curve colour, float spin, boolean cube) implements Layer {
        @Override
        public float tail() {
            return life[1];
        }
    }

    /** A ribbon swept by the edge {@code from}..{@code to}. {@code width} and {@code colour} go by age. */
    public record Trail(Common common, float[] from, float[] to, float life, Curve width, Curve colour) implements Layer {
        @Override
        public float tail() {
            return life;
        }
    }

    /** A square rod along {@code direction}, or towards the target. {@code reach} is the visible part of the length. */
    public record Beam(Common common, boolean toTarget, float[] direction, float length, boolean stopAtBlocks, Curve reach,
                       Curve width, float taper, Curve colour, float tile, float scroll) implements Layer {
    }

    /** A flat band around the anchor. */
    public record Ring(Common common, Curve radius, Curve width, Curve colour, int segments, float spin) implements Layer {
    }

    /** A standing wall around the anchor that fades out upwards. {@code lean} moves its top outwards. */
    public record Shockwave(Common common, Curve radius, Curve height, float lean, Curve colour, int segments)
            implements Layer {
    }

    public record Lightning(Common common, boolean toTarget, float[] direction, float length, boolean stopAtBlocks,
                            Curve width, Curve colour, float jitter, int segments, int branches, float rate)
            implements Layer {
    }

    /** A flat picture; with {@code drape} it lies on the blocks up to {@code depth} above and below. */
    public record Decal(Common common, Curve size, Curve colour, float spin, boolean drape, float depth) implements Layer {
    }

    /** {@code strength} in degrees, falling to nothing at {@code radius}. */
    public record CameraShake(Common common, Curve strength, float frequency, float radius) implements Layer {
    }

    /** A tint over the whole screen, falling to nothing at {@code radius}. */
    public record Flash(Common common, Curve colour, float radius) implements Layer {
    }

    /**
     * Copies of the owner that stay where it was. One is left every {@code interval} seconds and lasts {@code life};
     * {@code colour} goes by its age. {@code textured} tints its own pictures instead of using plain colour.
     */
    public record Afterimage(Common common, float interval, float life, boolean textured, Curve colour) implements Layer {
        @Override
        public float tail() {
            return life;
        }
    }

    public EffectDefinition {
        layers = List.copyOf(layers);
    }

    /** Seconds until nothing is left. */
    public float length() {
        float end = 0;
        for (Layer l : layers) {
            end = Math.max(end, l.common().end() + l.tail());
        }
        return end;
    }

    /** No layer draws anything further than this from where the anchor is or was; blocks, at scale 1. */
    float reach() {
        float reach = 0;
        for (Layer l : layers) {
            float r = switch (l) {
                case Emitter e -> norm(e.extent) + e.speed[1] * e.life[1] + Math.abs(e.gravity) * e.life[1] * e.life[1] / 2
                        + e.size.max();
                case Trail t -> Math.max(norm(t.from), norm(t.to));
                case Beam b -> b.length + b.width.max() * Math.max(1, b.taper);
                case Ring r2 -> r2.radius.max() + r2.width.max();
                case Shockwave s -> s.radius.max() + s.height.max() * (1 + Math.abs(s.lean));
                case Lightning b -> b.length * (1.6f + 2 * b.jitter) + b.width.max();
                case Decal d -> d.size.max() + d.depth;
                case Afterimage a -> 0;
                case CameraShake s -> 0;
                case Flash f -> 0;
            };
            reach = Math.max(reach, norm(l.common().offset) + r);
        }
        return reach;
    }

    private static float norm(float[] v) {
        return (float) Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    }

    /** How long the way of the anchor has to be remembered. */
    float memory() {
        float m = 0;
        for (Layer l : layers) {
            m = Math.max(m, l instanceof Trail || l instanceof Emitter e && e.world ? l.tail() : 0);
        }
        return m;
    }
}
