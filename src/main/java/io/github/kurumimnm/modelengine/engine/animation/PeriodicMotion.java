package io.github.kurumimnm.modelengine.engine.animation;

import io.github.kurumimnm.modelengine.engine.model.Pose;
import org.joml.Vector3fc;

/**
 * Endless sine motion on top of a pose: breathing, hovering, swaying.
 *
 * @param amplitude radians for a rotation about {@code axis}, blocks for a shift along it
 * @param phase     0 to 1, part of the period to start at
 */
public record PeriodicMotion(int bone, boolean rotation, Vector3fc axis, float amplitude, float period, float phase) {
    public PeriodicMotion {
        if (!(period > 0) || !(Math.abs(axis.length() - 1) < 1e-3f)) {
            throw new IllegalArgumentException("needs a positive period and an axis of length 1");
        }
    }

    public void apply(double time, Pose pose) {
        float a = amplitude * (float) Math.sin(2 * Math.PI * (time / period + phase));
        if (rotation) {
            pose.rotation[bone].rotateAxis(a, axis);
        } else {
            pose.translation[bone].add(axis.x() * a, axis.y() * a, axis.z() * a);
        }
    }
}
