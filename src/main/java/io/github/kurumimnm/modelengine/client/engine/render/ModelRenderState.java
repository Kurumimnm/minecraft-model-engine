package io.github.kurumimnm.modelengine.client.engine.render;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexConsumer;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.util.LightCoordsUtil;
import org.joml.Matrix3f;
import org.joml.Matrix4f;
import org.joml.Vector3f;

/**
 * Everything needed to draw a model once, detached from the instance it came from. Minecraft extracts state first
 * and draws later, so the bone matrices are copies.
 */
public final class ModelRenderState {
    private final LoadedModel model;
    private final Matrix4f[] bones;
    public int light = LightCoordsUtil.FULL_BRIGHT;
    public int overlay = OverlayTexture.NO_OVERLAY;
    /** ARGB multiplied with the texture. */
    public int tint = -1;

    public ModelRenderState(LoadedModel model, Pose pose) {
        if (pose.model() != model.definition()) {
            throw new IllegalArgumentException("the pose belongs to another model or an older reload of it");
        }
        this.model = model;
        bones = pose.snapshot();
    }

    public LoadedModel model() {
        return model;
    }

    /** min x y z, max x y z after {@code root}; for culling. */
    public float[] bounds(Matrix4f root) {
        return model.geometry().bounds(bones, root);
    }

    /** Hands the model to Minecraft's own queue. {@code poseStack} maps model space to camera-relative space. */
    public void submit(PoseStack poseStack, SubmitNodeCollector collector) {
        for (ModelGeometry.Batch b : model.geometry().batches()) {
            LoadedModel.Layer layer = model.layer(b.material);
            collector.submitCustomGeometry(poseStack, layer.base(), (pose, out) -> emit(b, pose, out, light, tint));
            if (layer.glow() != null) {
                collector.submitCustomGeometry(poseStack, layer.glow(),
                        (pose, out) -> emit(b, pose, out, LightCoordsUtil.FULL_BRIGHT, tint));
            }
        }
    }

    private void emit(ModelGeometry.Batch b, PoseStack.Pose root, VertexConsumer out, int light, int tint) {
        Matrix4f m = new Matrix4f();
        Matrix3f nm = new Matrix3f();
        Vector3f v = new Vector3f();
        Vector3f n = new Vector3f();
        int bone = -1;
        boolean flip = false;
        for (int q = 0; q < b.quads; q++) {
            if (b.bone[q] != bone) {
                bone = b.bone[q];
                root.pose().mul(bones[bone], m);
                m.normal(nm);
                // a mirrored bone turns the winding round; swap it back so culling keeps the outside
                flip = m.determinant3x3() < 0;
            }
            nm.transform(n.set(b.normals[q * 3], b.normals[q * 3 + 1], b.normals[q * 3 + 2])).normalize();
            for (int i = 0; i < 4; i++) {
                int k = q * 20 + (flip ? 3 - i : i) * 5;
                m.transformPosition(v.set(b.corners[k], b.corners[k + 1], b.corners[k + 2]));
                out.addVertex(v.x, v.y, v.z, tint, b.corners[k + 3], b.corners[k + 4], overlay, light, n.x, n.y, n.z);
            }
        }
    }
}
