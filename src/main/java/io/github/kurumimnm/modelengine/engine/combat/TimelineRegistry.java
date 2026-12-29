package io.github.kurumimnm.modelengine.engine.combat;

import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.io.IOException;
import java.io.Reader;
import java.util.Map;
import java.util.TreeMap;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.resources.ResourceManager;
import net.minecraft.server.packs.resources.SimplePreparableReloadListener;
import net.minecraft.util.profiling.ProfilerFiller;
import org.jspecify.annotations.Nullable;

/** Timelines from {@code data/<namespace>/model_engine/<path>.timeline.json}. A broken file is logged and left out. */
public final class TimelineRegistry extends SimplePreparableReloadListener<Map<Identifier, TimelineDefinition>> {
    public static final TimelineRegistry INSTANCE = new TimelineRegistry();
    private static final String FOLDER = "model_engine";
    private static final String END = ".timeline.json";

    private volatile Map<Identifier, TimelineDefinition> timelines = Map.of();

    private TimelineRegistry() {
    }

    public @Nullable TimelineDefinition get(Identifier id) {
        return timelines.get(id);
    }

    public java.util.Set<Identifier> ids() {
        return timelines.keySet();
    }

    @Override
    protected Map<Identifier, TimelineDefinition> prepare(ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, TimelineDefinition> out = new TreeMap<>();
        manager.listResources(FOLDER, i -> i.getPath().endsWith(END)).forEach((file, resource) -> {
            String p = file.getPath();
            Identifier id = file.withPath(p.substring(FOLDER.length() + 1, p.length() - END.length()));
            try (Reader r = resource.openAsReader()) {
                out.put(id, TimelineParser.parse(id.toString(), JsonParser.parseReader(r)));
            } catch (IOException | JsonParseException | ModelFormatException e) {
                ModelEngine.LOGGER.error("Timeline {} from pack '{}' cannot be used: {}", id, resource.sourcePackId(), e.getMessage());
            }
        });
        return out;
    }

    @Override
    protected void apply(Map<Identifier, TimelineDefinition> next, ResourceManager manager, ProfilerFiller profiler) {
        timelines = Map.copyOf(next);
        ModelEngine.LOGGER.info("Loaded {} timelines", next.size());
    }
}
