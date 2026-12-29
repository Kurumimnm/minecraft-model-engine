package io.github.kurumimnm.modelengine.engine.model;

import java.util.ArrayList;
import java.util.List;
import org.joml.Matrix4fc;
import org.joml.Vector3f;

/** Quads of a model in bone space, grouped by material. Built once per definition and shared. */
public final class ModelGeometry {
    /** Per quad: bone, 4 corners of x y z u v, normal. */
    public static final class Batch {
        public final int material;
        public final int quads;
        public final int[] bone;
        /** 20 floats per quad: four times x, y, z, u, v. */
        public final float[] corners;
        /** 3 floats per quad. */
        public final float[] normals;

        private Batch(int material, List<int[]> bones, List<float[]> corners, List<float[]> normals) {
            this.material = material;
            quads = bones.size();
            bone = new int[quads];
            this.corners = new float[quads * 20];
            this.normals = new float[quads * 3];
            for (int i = 0; i < quads; i++) {
                bone[i] = bones.get(i)[0];
                System.arraycopy(corners.get(i), 0, this.corners, i * 20, 20);
                System.arraycopy(normals.get(i), 0, this.normals, i * 3, 3);
            }
        }
    }

    private final List<Batch> batches = new ArrayList<>();
    /** Per bone: min x y z, max x y z of its cuboids; null when the bone has none. */
    private final float[][] boneBounds;
    private int quadCount;

    public ModelGeometry(ModelDefinition model) {
        boneBounds = new float[model.bones().size()][];
        Vector3f v = new Vector3f();
        for (int m = 0; m < model.materials().size(); m++) {
            List<int[]> bones = new ArrayList<>();
            List<float[]> corners = new ArrayList<>();
            List<float[]> normals = new ArrayList<>();
            for (ModelDefinition.Cuboid c : model.cuboids()) {
                if (c.material() != m) {
                    continue;
                }
                for (Face f : Face.values()) {
                    float[] uv = c.uv()[f.ordinal()];
                    float[] q = new float[20];
                    for (int i = 0; i < 4; i++) {
                        v.set(f.corner(i, 0), f.corner(i, 1), f.corner(i, 2)).mul(c.size()).mul(0.5f);
                        c.rotation().transform(v).add(c.center());
                        q[i * 5] = v.x;
                        q[i * 5 + 1] = v.y;
                        q[i * 5 + 2] = v.z;
                        grow(c.bone(), v);
                        if (uv != null) {
                            q[i * 5 + 3] = i < 2 ? uv[0] : uv[2];
                            q[i * 5 + 4] = i == 0 || i == 3 ? uv[1] : uv[3];
                        }
                    }
                    if (uv == null) {
                        continue;
                    }
                    c.rotation().transform(v.set(f.nx, f.ny, f.nz));
                    bones.add(new int[] {c.bone()});
                    corners.add(q);
                    normals.add(new float[] {v.x, v.y, v.z});
                }
            }
            if (!bones.isEmpty()) {
                batches.add(new Batch(m, bones, corners, normals));
                quadCount += bones.size();
            }
        }
    }

    private void grow(int bone, Vector3f v) {
        float[] b = boneBounds[bone];
        if (b == null) {
            boneBounds[bone] = new float[] {v.x, v.y, v.z, v.x, v.y, v.z};
            return;
        }
        for (int a = 0; a < 3; a++) {
            b[a] = Math.min(b[a], v.get(a));
            b[a + 3] = Math.max(b[a + 3], v.get(a));
        }
    }

    public List<Batch> batches() {
        return batches;
    }

    public int quadCount() {
        return quadCount;
    }

    /**
     * Box around everything visible in the current pose: min x y z, max x y z in the space of {@code root}
     * (for example model to world without the camera). Used for culling only, never for gameplay hits.
     */
    public float[] bounds(Matrix4fc[] bones, Matrix4fc root) {
        float inf = Float.POSITIVE_INFINITY;
        float[] out = {inf, inf, inf, -inf, -inf, -inf};
        Vector3f v = new Vector3f();
        for (int i = 0; i < boneBounds.length; i++) {
            float[] b = boneBounds[i];
            if (b == null) {
                continue;
            }
            for (int k = 0; k < 8; k++) {
                v.set(b[(k & 1) * 3], b[1 + (k >> 1 & 1) * 3], b[2 + (k >> 2) * 3]);
                root.transformPosition(bones[i].transformPosition(v));
                for (int a = 0; a < 3; a++) {
                    out[a] = Math.min(out[a], v.get(a));
                    out[a + 3] = Math.max(out[a + 3], v.get(a));
                }
            }
        }
        return out[0] > out[3] ? new float[6] : out;
    }
}
