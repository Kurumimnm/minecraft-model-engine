package io.github.kurumimnm.modelengine.client.engine.render;

import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.github.kurumimnm.modelengine.engine.model.ModelParser;
import java.io.IOException;
import java.io.Reader;
import java.util.HashSet;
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

/**
 * All models from {@code assets/<namespace>/model_engine/<path>/model.json}, known as {@code namespace:path}.
 * Files are parsed off the render thread; the finished set replaces the old one in a single step, so a frame
 * sees either the old models or the new ones. A broken file never stops the game: it is logged and shown as a
 * magenta cube.
 */
public final class ModelRegistry extends SimplePreparableReloadListener<Map<Identifier, ModelDefinition>> {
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
            return new LoadedModel(i, ModelDefinition.placeholder(i.toString()), true);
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
    protected Map<Identifier, ModelDefinition> prepare(ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, ModelDefinition> out = new TreeMap<>();
        manager.listResources(FOLDER, i -> i.getPath().endsWith(FILE)).forEach((file, resource) -> {
            String p = file.getPath();
            Identifier id = file.withPath(p.substring(FOLDER.length() + 1, p.length() - FILE.length()));
            out.put(id, read(id, resource));
        });
        return out;
    }

    /** The model, or null as a marker for a broken one. */
    private static ModelDefinition read(Identifier id, Resource resource) {
        try (Reader r = resource.openAsReader()) {
            ModelDefinition d = ModelParser.parse(JsonParser.parseReader(r));
            if (!d.id().equals(id.toString())) {
                ModelEngine.LOGGER.warn("Model {} calls itself {}; the folder decides", id, d.id());
            }
            return d;
        } catch (IOException | JsonParseException | ModelFormatException e) {
            ModelEngine.LOGGER.error("Model {} from pack '{}' cannot be used: {}", id, resource.sourcePackId(), e.getMessage());
            return null;
        }
    }

    @Override
    protected void apply(Map<Identifier, ModelDefinition> parsed, ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, LoadedModel> next = new TreeMap<>();
        Set<Identifier> used = new HashSet<>();
        parsed.forEach((id, def) -> {
            LoadedModel m = new LoadedModel(id, def != null ? def : ModelDefinition.placeholder(id.toString()), def == null);
            for (Identifier t : m.textures()) {
                if (manager.getResource(t).isEmpty()) {
                    ModelEngine.LOGGER.error("Model {} needs the missing texture {}", id, t);
                }
            }
            used.addAll(m.textures());
            next.put(id, m);
        });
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
