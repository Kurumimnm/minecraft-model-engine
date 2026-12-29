package io.github.kurumimnm.modelengine.client.engine.vfx;

import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRegistry;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition;
import io.github.kurumimnm.modelengine.engine.vfx.EffectParser;
import java.io.IOException;
import java.io.Reader;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.resources.ResourceManager;
import net.minecraft.server.packs.resources.SimplePreparableReloadListener;
import net.minecraft.util.profiling.ProfilerFiller;
import org.jspecify.annotations.Nullable;

/** Effects from {@code assets/<namespace>/model_engine/<path>.vfx.json}. A broken or missing one shows nothing. */
public final class EffectRegistry extends SimplePreparableReloadListener<Map<Identifier, EffectDefinition>> {
    public static final EffectRegistry INSTANCE = new EffectRegistry();
    private static final String END = ".vfx.json";

    private volatile Map<Identifier, EffectDefinition> effects = Map.of();
    private final Set<Identifier> missing = new HashSet<>();
    private volatile int generation;

    private EffectRegistry() {
    }

    /** Render thread only. */
    public @Nullable EffectDefinition get(Identifier id) {
        EffectDefinition d = effects.get(id);
        if (d == null && missing.add(id)) {
            ModelEngine.LOGGER.warn("Effect {} does not exist; nothing is shown", id);
        }
        return d;
    }

    public Set<Identifier> ids() {
        return effects.keySet();
    }

    public int generation() {
        return generation;
    }

    @Override
    protected Map<Identifier, EffectDefinition> prepare(ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, EffectDefinition> out = new TreeMap<>();
        manager.listResources(ModelRegistry.FOLDER, i -> i.getPath().endsWith(END)).forEach((file, resource) -> {
            String p = file.getPath();
            Identifier id = file.withPath(p.substring(ModelRegistry.FOLDER.length() + 1, p.length() - END.length()));
            try (Reader r = resource.openAsReader()) {
                EffectDefinition d = EffectParser.parse(id.toString(), JsonParser.parseReader(r));
                for (EffectDefinition.Layer l : d.layers()) {
                    String t = l.common().texture();
                    if (t != null && manager.getResource(Identifier.parse(t)).isEmpty()) {
                        ModelEngine.LOGGER.error("Effect {} needs the missing texture {}", id, t);
                    }
                }
                out.put(id, d);
            } catch (IOException | JsonParseException | ModelFormatException e) {
                ModelEngine.LOGGER.error("Effect {} from pack '{}' cannot be used: {}", id, resource.sourcePackId(), e.getMessage());
            }
        });
        return out;
    }

    @Override
    protected void apply(Map<Identifier, EffectDefinition> next, ResourceManager manager, ProfilerFiller profiler) {
        effects = Map.copyOf(next);
        missing.clear();
        generation++;
        ModelEngine.LOGGER.info("Loaded {} effects", next.size());
    }
}
