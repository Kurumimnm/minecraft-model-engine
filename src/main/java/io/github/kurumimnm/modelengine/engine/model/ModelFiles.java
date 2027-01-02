package io.github.kurumimnm.modelengine.engine.model;

import com.google.gson.JsonElement;
import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.ModelEngine;
import java.io.IOException;
import java.io.Reader;
import java.util.Map;
import java.util.TreeMap;
import net.minecraft.resources.Identifier;
import net.minecraft.server.packs.resources.ResourceManager;
import net.minecraft.server.packs.resources.SimplePreparableReloadListener;
import net.minecraft.util.profiling.ProfilerFiller;
import org.jspecify.annotations.Nullable;

/** One file of every model, {@code <namespace>/model_engine/<model>/<file>.json}, by the name of the model. A broken one is logged and left out. */
public final class ModelFiles<T> extends SimplePreparableReloadListener<Map<Identifier, T>> {
    @FunctionalInterface
    public interface Reading<T> {
        T parse(String name, JsonElement json) throws ModelFormatException;
    }

    private static final String FOLDER = "model_engine";

    private final String end;
    private final String what;
    private final Reading<T> reading;
    private volatile Map<Identifier, T> all = Map.of();

    public ModelFiles(String file, String what, Reading<T> reading) {
        end = "/" + file + ".json";
        this.what = what;
        this.reading = reading;
    }

    public @Nullable T get(@Nullable Identifier model) {
        return model == null ? null : all.get(model);
    }

    @Override
    protected Map<Identifier, T> prepare(ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, T> out = new TreeMap<>();
        manager.listResources(FOLDER, i -> i.getPath().endsWith(end)).forEach((file, resource) -> {
            String p = file.getPath();
            Identifier id = file.withPath(p.substring(FOLDER.length() + 1, p.length() - end.length()));
            try (Reader r = resource.openAsReader()) {
                out.put(id, reading.parse(id.toString(), JsonParser.parseReader(r)));
            } catch (IOException | JsonParseException | ModelFormatException e) {
                ModelEngine.LOGGER.error("{} of {} from pack '{}' cannot be used: {}", what, id, resource.sourcePackId(), e.getMessage());
            }
        });
        return out;
    }

    @Override
    protected void apply(Map<Identifier, T> next, ResourceManager manager, ProfilerFiller profiler) {
        all = Map.copyOf(next);
        ModelEngine.LOGGER.info("Loaded {} of {} models", what, next.size());
    }
}
