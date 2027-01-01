package io.github.kurumimnm.modelengine.engine.vfx;

import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import java.util.ArrayList;
import java.util.List;
import java.util.function.IntFunction;
import org.joml.Matrix4f;
import org.joml.Matrix4fc;
import org.joml.Vector3f;

/** What a model looked like at one moment, standing still in the world. Afterimages are made of these. */
public final class Figure {
    /** {@code data} is x y z u v for every corner, four corners a side, around the place of the figure. */
    private record Part(String texture, float[] data) {
    }

    private final double x;
    private final double y;
    private final double z;
    private final List<Part> parts = new ArrayList<>();
    private final float[] box = {Float.MAX_VALUE, Float.MAX_VALUE, Float.MAX_VALUE, -Float.MAX_VALUE, -Float.MAX_VALUE, -Float.MAX_VALUE};

    /**
     * @param root model space to the world around x y z
     * @param textures the picture of every material, as namespace:path
     */
    public Figure(double x, double y, double z, Matrix4fc root, ModelGeometry geometry, Matrix4fc[] bones, IntFunction<String> textures) {
        this.x = x;
        this.y = y;
        this.z = z;
        Matrix4f m = new Matrix4f();
        Vector3f v = new Vector3f();
        for (ModelGeometry.Batch b : geometry.batches()) {
            float[] out = b.corners.clone();
            for (int q = 0; q < b.quads; q++) {
                root.mul(bones[b.bone[q]], m);
                // a mirrored bone turns the winding round, and the winding tells front from back
                boolean flip = m.determinant3x3() < 0;
                for (int i = 0; i < 4; i++) {
                    int from = (q * 4 + (flip ? 3 - i : i)) * 5;
                    m.transformPosition(v.set(b.corners[from], b.corners[from + 1], b.corners[from + 2]));
                    put(out, (q * 4 + i) * 5, v, b.corners[from + 3], b.corners[from + 4]);
                }
            }
            parts.add(new Part(textures.apply(b.material), out));
        }
        if (geometry.meshes().isEmpty()) {
            return;
        }
        Matrix4f[] skin = geometry.skin(bones);
        boolean flip = root.determinant3x3() < 0;
        for (ModelDefinition.Mesh mesh : geometry.meshes()) {
            float[] moved = ModelGeometry.deform(mesh, skin);
            int[] ix = mesh.indices();
            float[] out = new float[ix.length / 3 * 20];
            for (int t = 0; t < ix.length; t += 3) {
                for (int i = 0; i < 4; i++) {
                    int c = Math.min(i, 2);
                    int k = ix[t + (flip ? 2 - c : c)];
                    root.transformPosition(v.set(moved[k * 6], moved[k * 6 + 1], moved[k * 6 + 2]));
                    put(out, (t / 3 * 4 + i) * 5, v, mesh.uvs()[k * 2], mesh.uvs()[k * 2 + 1]);
                }
            }
            parts.add(new Part(textures.apply(mesh.material()), out));
        }
    }

    private void put(float[] out, int at, Vector3f v, float u, float w) {
        out[at] = v.x;
        out[at + 1] = v.y;
        out[at + 2] = v.z;
        out[at + 3] = u;
        out[at + 4] = w;
        for (int k = 0; k < 3; k++) {
            box[k] = Math.min(box[k], v.get(k));
            box[k + 3] = Math.max(box[k + 3], v.get(k));
        }
    }

    /** Widens a box in the world so that it holds the figure. */
    void grow(double[] b) {
        double[] at = {x, y, z};
        for (int k = 0; k < 3 && box[0] <= box[3]; k++) {
            b[k] = Math.min(b[k], at[k] + box[k]);
            b[k + 3] = Math.max(b[k + 3], at[k] + box[k + 3]);
        }
    }

    /** Adds the sides that face the viewer. The far ones would shine through and blur the shape. */
    void draw(EffectInstance.View view, int argb, Target quads) {
        double dx = x - view.x();
        double dy = y - view.y();
        double dz = z - view.z();
        Vector3f a = new Vector3f();
        Vector3f b = new Vector3f();
        for (Part p : parts) {
            Quads q = quads.of(p.texture);
            float[] d = p.data;
            for (int i = 0; i < d.length; i += 20) {
                a.set(d[i + 5] - d[i], d[i + 6] - d[i + 1], d[i + 7] - d[i + 2]);
                b.set(d[i + 10] - d[i], d[i + 11] - d[i + 1], d[i + 12] - d[i + 2]);
                a.cross(b);
                if (a.x * (dx + d[i]) + a.y * (dy + d[i + 1]) + a.z * (dz + d[i + 2]) >= 0) {
                    continue;
                }
                for (int k = i; k < i + 20; k += 5) {
                    q.vertex(dx + d[k], dy + d[k + 1], dz + d[k + 2], d[k + 3], d[k + 4], argb);
                }
            }
        }
    }

    interface Target {
        Quads of(String texture);
    }
}
