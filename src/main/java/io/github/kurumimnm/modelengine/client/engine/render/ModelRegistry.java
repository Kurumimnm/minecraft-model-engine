package io.github.kurumimnm.modelengine.client.engine.render;

import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.animation.AnimationParser;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.github.kurumimnm.modelengine.engine.model.ModelParser;
import java.io.IOException;
import java.io.Reader;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import net.minecraft.client.Minecraft;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.resources.Resource;
import net.minecraft.server.packs.resources.ResourceManager;
import net.minecraft.server.packs.resources.SimplePreparableReloadListener;
import net.minecraft.util.profiling.ProfilerFiller;
import org.jspecify.annotations.Nullable;

/**
 * All models from {@code assets/<namespace>/model_engine/<path>/model.json}, known as {@code namespace:path}.
 * Files are parsed off the render thread; the finished set replaces the old one in a single step, so a frame
 * sees either the old models or the new ones. A broken file never stops the game: it is logged and shown as a
 * magenta cube.
 */
public final class ModelRegistry extends SimplePreparableReloadListener<Map<Identifier, ModelRegistry.Parsed>> {
    /** {@code definition} is null for a broken model. */
    protected record Parsed(@Nullable ModelDefinition definition, Map<String, AnimationClip> clips) {
    }

    public static final String FOLDER = "model_engine";
    public static final ModelRegistry INSTANCE = new ModelRegistry();
    private static final String FILE = "/model.json";

    private volatile Map<Identifier, LoadedModel> models = Map.of();
    private final Map<Identifier, LoadedModel> missing = new ConcurrentHashMap<>();
    private volatile int generation;

    private ModelRegistry() {
    }

    /** The current model, or the placeholder cube. Do not keep the result across reloads. */
    public LoadedModel get(Identifier id) {
        LoadedModel m = models.get(id);
        return m != null ? m : missing.computeIfAbsent(id, i -> {
            ModelEngine.LOGGER.warn("Model {} does not exist; showing the placeholder", i);
            return new LoadedModel(i, ModelDefinition.placeholder(i.toString()), Map.of(), true);
        });
    }

    public Set<Identifier> ids() {
        return models.keySet();
    }

    /** Goes up with every reload, so holders of a pose know when to rebuild it. */
    public int generation() {
        return generation;
    }

    @Override
    protected Map<Identifier, Parsed> prepare(ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, Parsed> out = new TreeMap<>();
        manager.listResources(FOLDER, i -> i.getPath().endsWith(FILE)).forEach((file, resource) -> {
            String p = file.getPath();
            Identifier id = file.withPath(p.substring(FOLDER.length() + 1, p.length() - FILE.length()));
            out.put(id, read(id, resource, manager));
        });
        return out;
    }

    private static Parsed read(Identifier id, Resource resource, ResourceManager manager) {
        ModelDefinition d;
        try (Reader r = resource.openAsReader()) {
            d = ModelParser.parse(JsonParser.parseReader(r));
        } catch (IOException | JsonParseException | ModelFormatException e) {
            ModelEngine.LOGGER.error("Model {} from pack '{}' cannot be used: {}", id, resource.sourcePackId(), e.getMessage());
            return new Parsed(null, Map.of());
        }
        if (!d.id().equals(id.toString())) {
            ModelEngine.LOGGER.warn("Model {} calls itself {}; the folder decides", id, d.id());
        }
        // a broken clip costs that clip, not the model
        Map<String, AnimationClip> clips = new TreeMap<>();
        d.animationPaths().forEach((name, path) -> {
            Identifier file = id.withPath(FOLDER + "/" + id.getPath() + "/" + path);
            Resource source = manager.getResource(file).orElse(null);
            if (source == null) {
                ModelEngine.LOGGER.error("Model {} needs the missing animation {}", id, file);
                return;
            }
            try (Reader r = source.openAsReader()) {
                clips.put(name, AnimationParser.parse(name, JsonParser.parseReader(r), d));
            } catch (IOException | JsonParseException | ModelFormatException e) {
                ModelEngine.LOGGER.error("Animation {} from pack '{}' cannot be used: {}", file, source.sourcePackId(), e.getMessage());
            }
        });
        return new Parsed(d, clips);
    }

    private static boolean sameBones(ModelDefinition a, ModelDefinition b) {
        return a.bones().equals(b.bones());
    }

    @Override
    protected void apply(Map<Identifier, Parsed> parsed, ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, LoadedModel> next = new TreeMap<>();
        Set<Identifier> used = new HashSet<>();
        parsed.forEach((id, p) -> {
            boolean broken = p.definition() == null;
            LoadedModel m = new LoadedModel(id, broken ? ModelDefinition.placeholder(id.toString()) : p.definition(),
                    p.clips(), broken);
            for (Identifier t : m.textures()) {
                if (manager.getResource(t).isEmpty()) {
                    ModelEngine.LOGGER.error("Model {} needs the missing texture {}", id, t);
                }
            }
            m.glows().forEach((glow, base) -> {
                if (manager.getResource(glow).isPresent() && manager.getResource(base).isPresent()) {
                    Minecraft.getInstance().getTextureManager().registerAndLoad(glow, new GlowTexture(glow, base));
                }
            });
            used.addAll(m.textures());
            next.put(id, m);
        });
        for (LoadedModel m : next.values()) {
            List<LoadedModel> lods = new ArrayList<>();
            for (ModelDefinition.Lod l : m.definition().lods()) {
                LoadedModel low = next.get(m.id().withSuffix("/" + l.path()));
                if (low == null || low.isPlaceholder() || !sameBones(m.definition(), low.definition())) {
                    ModelEngine.LOGGER.error("Model {} cannot use its level of detail '{}': it is missing or has other bones; "
                            + "the full model is shown instead", m.id(), l.path());
                    low = null;
                }
                lods.add(low);
            }
            m.setLods(lods);
        }
        Map<Identifier, LoadedModel> old = models;
        models = Map.copyOf(next);
        missing.clear();
        generation++;
        // textures nobody refers to any more would otherwise stay on the GPU for the rest of the session
        for (LoadedModel m : old.values()) {
            for (Identifier t : m.textures()) {
                if (used.add(t)) {
                    Minecraft.getInstance().getTextureManager().release(t);
                }
            }
        }
        ModelEngine.LOGGER.info("Loaded {} models", next.size());
    }
}
