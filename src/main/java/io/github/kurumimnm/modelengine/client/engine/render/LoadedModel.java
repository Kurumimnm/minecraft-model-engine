package io.github.kurumimnm.modelengine.client.engine.render;

import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelGeometry;
import java.util.ArrayList;
import java.util.HashMap;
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
    /** As long as the levels of the definition; null for one that cannot be used. */
    private List<@Nullable LoadedModel> lods = List.of();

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

    /** The picture of a material, as namespace:path. */
    String picture(int material) {
        return (placeholder ? MissingTextureAtlasSprite.getLocation() : texture(definition.materials().get(material).baseColor())).toString();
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

    /** Once, before anybody sees the model. */
    void setLods(List<@Nullable LoadedModel> lods) {
        this.lods = lods;
    }

    public int levels() {
        return lods.size() + 1;
    }

    /** The version to draw at a level of detail; level 0 is this model. */
    public LoadedModel atLevel(int level) {
        LoadedModel m = level == 0 ? this : lods.get(level - 1);
        return m == null ? this : m;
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

    /** Glow picture to the base picture it lies on. */
    Map<Identifier, Identifier> glows() {
        Map<Identifier, Identifier> out = new HashMap<>();
        if (!placeholder) {
            for (ModelDefinition.Material m : definition.materials()) {
                if (m.emissive() != null) {
                    out.put(texture(m.emissive()), texture(m.baseColor()));
                }
            }
        }
        return out;
    }
}
