package io.github.kurumimnm.modelengine.client.engine.render;

import com.mojang.blaze3d.platform.NativeImage;
import io.github.kurumimnm.modelengine.engine.model.Glow;
import java.io.IOException;
import net.minecraft.client.renderer.texture.SimpleTexture;
import net.minecraft.client.renderer.texture.TextureContents;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.resources.ResourceManager;

/** The glow picture of a material, ready to be blended over its base picture. */
final class GlowTexture extends SimpleTexture {
    private final Identifier base;

    GlowTexture(Identifier glow, Identifier base) {
        super(glow);
        this.base = base;
    }

    @Override
    public TextureContents loadContents(ResourceManager manager) throws IOException {
        TextureContents contents = super.loadContents(manager);
        try (TextureContents under = TextureContents.load(manager, base)) {
            NativeImage a = under.image();
            NativeImage g = contents.image();
            if (a.getWidth() == g.getWidth() && a.getHeight() == g.getHeight()) {
                for (int y = 0; y < g.getHeight(); y++) {
                    for (int x = 0; x < g.getWidth(); x++) {
                        g.setPixel(x, y, Glow.over(a.getPixel(x, y), g.getPixel(x, y)));
                    }
                }
            }
            return contents;
        } catch (IOException | RuntimeException e) {
            contents.close();
            throw e;
        }
    }
}
