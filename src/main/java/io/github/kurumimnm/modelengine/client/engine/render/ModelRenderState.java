package io.github.kurumimnm.modelengine.client.engine.render;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexConsumer;
import io.github.kurumimnm.modelengine.engine.model.AlphaMode;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.util.ArrayList;
import java.util.List;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.util.ARGB;
import net.minecraft.util.LightCoordsUtil;
import org.joml.Matrix3f;
import org.joml.Matrix4f;
import org.joml.Vector3f;

/**
 * Everything needed to draw a model once, detached from the instance it came from. Minecraft extracts state first
 * and draws later, so the bone matrices are copies.
 */
public final class ModelRenderState {
    private record Attached(Matrix4f at, ModelRenderState state) {
    }

    private final LoadedModel model;
    /** What is really drawn: the model or a simpler version with the same bones. */
    private final LoadedModel drawn;
    private final Matrix4f[] bones;
    private final List<Attached> attached = new ArrayList<>();
    public int light = LightCoordsUtil.FULL_BRIGHT;
    public int overlay = OverlayTexture.NO_OVERLAY;
    /** ARGB multiplied with the texture. */
    public int tint = -1;
    /** False leaves out the parts that shine by themselves. */
    public boolean glow = true;
    /** Darkens what does not shine by itself, for pictures in the GUI, where Minecraft ignores {@link #light}. */
    public float exposure = 1;

    public ModelRenderState(LoadedModel model, Pose pose) {
        this(model, pose, model);
    }

    ModelRenderState(LoadedModel model, Pose pose, LoadedModel drawn) {
        if (pose.model() != model.definition()) {
            throw new IllegalArgumentException("the pose belongs to another model or an older reload of it");
        }
        this.model = model;
        this.drawn = drawn;
        long begin = RenderStats.begin();
        bones = pose.snapshot();
        RenderStats.end(RenderStats.Phase.EXTRACT, begin);
    }

    public LoadedModel model() {
        return model;
    }

    /** Draws another model at a socket, in the light and tint that it was given itself. False without that socket. */
    public boolean attach(String socket, ModelRenderState other) {
        ModelDefinition.Socket s = model.definition().socket(socket);
        if (s == null || other == this) {
            return false;
        }
        attached.add(new Attached(new Matrix4f(bones[s.bone()]).translate(s.translation()).rotate(s.rotation()), other));
        return true;
    }

    /** Hands the model to Minecraft's own queue. {@code poseStack} maps model space to camera-relative space. */
    public void submit(PoseStack poseStack, SubmitNodeCollector collector) {
        submit(poseStack, collector, false);
    }

    /** For a {@code PictureInPictureRenderer}, whose projection turns the picture round once more. */
    public void submitToPicture(PoseStack poseStack, SubmitNodeCollector collector) {
        submit(poseStack, collector, true);
    }

    private void submit(PoseStack poseStack, SubmitNodeCollector collector, boolean mirrored) {
        RenderStats.count(1, 0, 0);
        int dimmed = exposure == 1 ? tint : ARGB.scaleRGB(tint, exposure);
        for (ModelGeometry.Batch b : drawn.geometry().batches()) {
            LoadedModel.Layer layer = drawn.layer(b.material);
            // cutout sides are drawn from behind as well, but the glow layer is not, so it needs both windings
            boolean open = drawn.definition().materials().get(b.material).alphaMode() == AlphaMode.CUTOUT;
            collector.submitCustomGeometry(poseStack, layer.base(), (pose, out) -> emit(b, pose, out, light, dimmed, false, mirrored));
            if (glow && layer.glow() != null) {
                collector.submitCustomGeometry(poseStack, layer.glow(),
                        (pose, out) -> emit(b, pose, out, LightCoordsUtil.FULL_BRIGHT, tint, open, mirrored));
            }
        }
        if (!drawn.geometry().meshes().isEmpty()) {
            long begin = RenderStats.begin();
            Matrix4f[] skin = drawn.geometry().skin(bones);
            RenderStats.end(RenderStats.Phase.EXTRACT, begin);
            for (ModelDefinition.Mesh m : drawn.geometry().meshes()) {
                LoadedModel.Layer layer = drawn.layer(m.material());
                AlphaMode alpha = drawn.definition().materials().get(m.material()).alphaMode();
                begin = RenderStats.begin();
                float[] moved = ModelGeometry.deform(m, skin);
                RenderStats.end(RenderStats.Phase.EXTRACT, begin);
                collector.submitCustomGeometry(poseStack, layer.base(),
                        (pose, out) -> emit(m, moved, pose, out, light, dimmed, alpha == AlphaMode.TRANSLUCENT, mirrored));
                if (glow && layer.glow() != null) {
                    collector.submitCustomGeometry(poseStack, layer.glow(),
                            (pose, out) -> emit(m, moved, pose, out, LightCoordsUtil.FULL_BRIGHT, tint, alpha != AlphaMode.OPAQUE, mirrored));
                }
            }
        }
        for (Attached a : attached) {
            poseStack.pushPose();
            poseStack.mulPose(a.at);
            a.state.submit(poseStack, collector, mirrored);
            poseStack.popPose();
        }
    }

    private void emit(ModelGeometry.Batch b, PoseStack.Pose root, VertexConsumer out, int light, int tint, boolean bothSides,
                      boolean mirrored) {
        long begin = RenderStats.begin();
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
                flip = m.determinant3x3() < 0 != mirrored;
            }
            nm.transform(n.set(b.normals[q * 3], b.normals[q * 3 + 1], b.normals[q * 3 + 2])).normalize();
            for (int side = 0; side < (bothSides ? 2 : 1); side++) {
                for (int i = 0; i < 4; i++) {
                    int k = q * 20 + (flip == (side == 0) ? 3 - i : i) * 5;
                    m.transformPosition(v.set(b.corners[k], b.corners[k + 1], b.corners[k + 2]));
                    out.addVertex(v.x, v.y, v.z, tint, b.corners[k + 3], b.corners[k + 4], overlay, light, n.x, n.y, n.z);
                }
                n.negate();
            }
        }
        RenderStats.end(RenderStats.Phase.EMIT, begin);
        RenderStats.count(0, 1, b.quads * (bothSides ? 8 : 4));
    }

    /** Minecraft draws entities as quads, so a triangle becomes a quad whose last corner is doubled. */
    private void emit(ModelDefinition.Mesh mesh, float[] moved, PoseStack.Pose root, VertexConsumer out, int light, int tint,
                      boolean bothSides, boolean mirrored) {
        long begin = RenderStats.begin();
        Matrix4f m = root.pose();
        Matrix3f nm = m.normal(new Matrix3f());
        boolean flip = m.determinant3x3() < 0 != mirrored;
        Vector3f[] p = {new Vector3f(), new Vector3f(), new Vector3f()};
        Vector3f[] n = {new Vector3f(), new Vector3f(), new Vector3f()};
        Vector3f a = new Vector3f();
        Vector3f b = new Vector3f();
        int[] ix = mesh.indices();
        float[] normals = mesh.normals();
        for (int t = 0; t < ix.length; t += 3) {
            for (int i = 0; i < 3; i++) {
                int v = ix[t + i] * 6;
                m.transformPosition(p[i].set(moved[v], moved[v + 1], moved[v + 2]));
                nm.transform(n[i].set(moved[v + 3], moved[v + 4], moved[v + 5])).normalize();
            }
            if (same(normals, ix[t], ix[t + 1]) && same(normals, ix[t], ix[t + 2])) {
                // flat by design: keep it flat while the part bends
                p[1].sub(p[0], a).cross(p[2].sub(p[0], b));
                if (a.lengthSquared() > 1e-12f) {
                    n[0].set(a).mul(flip ? -1 : 1).normalize();
                    n[1].set(n[0]);
                    n[2].set(n[0]);
                }
            }
            for (int side = 0; side < (bothSides ? 2 : 1); side++) {
                for (int i = 0; i < 4; i++) {
                    int c = Math.min(i, 2);
                    c = flip == (side == 0) ? 2 - c : c;
                    int v = ix[t + c] * 2;
                    out.addVertex(p[c].x, p[c].y, p[c].z, tint, mesh.uvs()[v], mesh.uvs()[v + 1], overlay, light,
                            n[c].x, n[c].y, n[c].z);
                }
                for (Vector3f x : n) {
                    x.negate();
                }
            }
        }
        RenderStats.end(RenderStats.Phase.EMIT, begin);
        RenderStats.count(0, 1, ix.length / 3 * (bothSides ? 8 : 4));
    }

    private static boolean same(float[] n, int a, int b) {
        return n[a * 3] == n[b * 3] && n[a * 3 + 1] == n[b * 3 + 1] && n[a * 3 + 2] == n[b * 3 + 2];
    }
}
