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

    /** How long the way of the anchor has to be remembered. */
    float memory() {
        float m = 0;
        for (Layer l : layers) {
            m = Math.max(m, l instanceof Trail || l instanceof Emitter e && e.world ? l.tail() : 0);
        }
        return m;
    }
}
