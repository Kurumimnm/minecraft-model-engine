package io.github.kurumimnm.modelengine.engine.vfx;

import org.joml.Quaternionf;
import org.joml.Vector3d;
import org.joml.Vector3f;

/** Where an effect hangs at one moment, in the world. Doubles, so that it stays exact far from the origin. */
public record Anchor(double x, double y, double z, Quaternionf rotation, float scale) {
    public Vector3d apply(float px, float py, float pz) {
        Vector3f v = rotation.transform(new Vector3f(px, py, pz).mul(scale));
        return new Vector3d(x + v.x, y + v.y, z + v.z);
    }

    /** With an offset in the space of the anchor, and optionally level with the world. */
    Anchor local(float[] offset, boolean upright) {
        Vector3d p = apply(offset[0], offset[1], offset[2]);
        return new Anchor(p.x, p.y, p.z, upright ? new Quaternionf() : rotation, scale);
    }
}
