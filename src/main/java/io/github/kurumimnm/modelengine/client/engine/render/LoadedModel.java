package io.github.kurumimnm.modelengine.client.engine.render;

import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import net.minecraft.client.renderer.rendertype.RenderType;
import net.minecraft.client.renderer.rendertype.RenderTypes;
import net.minecraft.client.renderer.texture.MissingTextureAtlasSprite;
import net.minecraft.resources.Identifier;
import org.jspecify.annotations.Nullable;

/** A model ready to draw. Replaced as a whole on resource reload; never changed. */
public final class LoadedModel {
    /**
     * Render types of one material. {@code glow} is drawn on top: "eyes" is the only standard type that ignores
     * both the light map and the direction of the face ("entity translucent emissive" still shades by direction).
     */
    record Layer(RenderType base, @Nullable RenderType glow) {
    }

    private final Identifier id;
    private final ModelDefinition definition;
    private final ModelGeometry geometry;
    private final List<Layer> layers = new ArrayList<>();
    private final List<Identifier> textures = new ArrayList<>();
    private final boolean placeholder;
    private final Map<String, AnimationClip> clips;

    LoadedModel(Identifier id, ModelDefinition definition, Map<String, AnimationClip> clips, boolean placeholder) {
        this.clips = Map.copyOf(clips);
        this.id = id;
        this.definition = definition;
        this.placeholder = placeholder;
        geometry = new ModelGeometry(definition);
        for (ModelDefinition.Material m : definition.materials()) {
            Identifier base = placeholder ? MissingTextureAtlasSprite.getLocation() : texture(m.baseColor());
            layers.add(new Layer(switch (m.alphaMode()) {
                case OPAQUE -> RenderTypes.entitySolid(base);
                // both sides: through a hole you see the inside of the box, as in the converter preview
                case CUTOUT -> RenderTypes.entityCutout(base);
                case TRANSLUCENT -> RenderTypes.entityTranslucentCull(base);
            }, m.emissive() == null ? null : RenderTypes.eyes(texture(m.emissive()))));
        }
    }

    private Identifier texture(String path) {
        Identifier t = id.withPath(ModelRegistry.FOLDER + "/" + id.getPath() + "/" + path);
        if (!textures.contains(t)) {
            textures.add(t);
        }
        return t;
    }

    public Identifier id() {
        return id;
    }

    public ModelDefinition definition() {
        return definition;
    }

    public ModelGeometry geometry() {
        return geometry;
    }

    public Map<String, AnimationClip> clips() {
        return clips;
    }

    /** True for the magenta cube that stands in for a missing or broken model. */
    public boolean isPlaceholder() {
        return placeholder;
    }

    Layer layer(int material) {
        return layers.get(material);
    }

    List<Identifier> textures() {
        return textures;
    }
}
