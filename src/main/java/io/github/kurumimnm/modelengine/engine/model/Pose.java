package io.github.kurumimnm.modelengine.engine.model;

import org.joml.Matrix4f;
import org.joml.Quaternionf;
import org.joml.Vector3f;

/** Local bone transforms of one moment, and the model-space matrices computed from them. */
public final class Pose {
    private final ModelDefinition model;
    public final Vector3f[] translation;
    public final Quaternionf[] rotation;
    public final Vector3f[] scale;
    private final Matrix4f[] matrices;

    public Pose(ModelDefinition model) {
        int n = model.bones().size();
        this.model = model;
        translation = new Vector3f[n];
        rotation = new Quaternionf[n];
        scale = new Vector3f[n];
        matrices = new Matrix4f[n];
        for (int i = 0; i < n; i++) {
            translation[i] = new Vector3f();
            rotation[i] = new Quaternionf();
            scale[i] = new Vector3f();
            matrices[i] = new Matrix4f();
        }
        reset();
        update();
    }

    public ModelDefinition model() {
        return model;
    }

    /** Back to the rest pose. Call {@link #update()} afterwards. */
    public void reset() {
        for (int i = 0; i < translation.length; i++) {
            ModelDefinition.Bone b = model.bones().get(i);
            translation[i].set(b.translation());
            rotation[i].set(b.rotation());
            scale[i].set(b.scale());
        }
    }

    /** Recomputes the model-space matrices after local transforms changed. */
    public void update() {
        for (int i = 0; i < matrices.length; i++) {
            int p = model.bones().get(i).parent();
            Matrix4f m = p < 0 ? matrices[i].identity() : matrices[i].set(matrices[p]);
            m.translate(translation[i]).rotate(rotation[i]).scale(scale[i]);
        }
    }

    /** Bone space to model space. Valid until the next {@link #update()}. */
    public Matrix4f matrix(int bone) {
        return matrices[bone];
    }

    /** Socket space to model space. */
    public Matrix4f socket(ModelDefinition.Socket socket, Matrix4f out) {
        return out.set(matrices[socket.bone()]).translate(socket.translation()).rotate(socket.rotation());
    }

    /** Copies for a renderer that draws after this pose may have moved on. */
    public Matrix4f[] snapshot() {
        Matrix4f[] out = new Matrix4f[matrices.length];
        for (int i = 0; i < out.length; i++) {
            out[i] = new Matrix4f(matrices[i]);
        }
        return out;
    }
}
