package io.github.kurumimnm.modelengine.client.engine.viewer;

import com.mojang.blaze3d.platform.Lighting;
import com.mojang.blaze3d.vertex.PoseStack;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRenderState;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.navigation.ScreenRectangle;
import net.minecraft.client.gui.render.pip.PictureInPictureRenderer;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.state.gui.pip.PictureInPictureRenderState;
import org.joml.Matrix4f;
import org.jspecify.annotations.Nullable;

/** A model inside a rectangle of the screen, through the same render types as in the world. */
final class ViewerPicture extends PictureInPictureRenderer<ViewerPicture.State> {
    /** {@code view} maps the model to blocks around the middle of the rectangle; {@code scale} is GUI pixels per block. */
    record State(ModelRenderState model, Matrix4f view, int x0, int y0, int x1, int y1, float scale) implements PictureInPictureRenderState {
        @Override
        public @Nullable ScreenRectangle scissorArea() {
            return null;
        }

        @Override
        public ScreenRectangle bounds() {
            return new ScreenRectangle(x0, y0, x1 - x0, y1 - y0);
        }
    }

    @Override
    public Class<State> getRenderStateClass() {
        return State.class;
    }

    @Override
    protected void renderToTexture(State state, PoseStack poseStack, SubmitNodeCollector collector) {
        Minecraft.getInstance().gameRenderer.lighting().setupFor(Lighting.Entry.ENTITY_IN_UI);
        poseStack.mulPose(state.view);
        state.model.submitToPicture(poseStack, collector);
    }

    @Override
    protected float getTranslateY(int height, int guiScale) {
        return height / 2f;
    }

    @Override
    protected String getTextureLabel() {
        return "model viewer";
    }
}
