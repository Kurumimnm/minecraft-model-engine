package io.github.kurumimnm.modelengine.engine.hitbox;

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
import net.minecraft.world.level.Level;
import org.jspecify.annotations.Nullable;

/**
 * Hitboxes from {@code <namespace>/model_engine/<model>/hitbox.json}. The server decides about hits and reads
 * {@code data/}; a client finds what the crosshair is on and reads the same file below {@code assets/}.
 */
public final class HitboxRegistry extends SimplePreparableReloadListener<Map<Identifier, HitboxDefinition>> {
    public static final HitboxRegistry SERVER = new HitboxRegistry();
    public static final HitboxRegistry CLIENT = new HitboxRegistry();
    private static final String FOLDER = "model_engine";
    private static final String END = "/hitbox.json";

    private volatile Map<Identifier, HitboxDefinition> all = Map.of();

    private HitboxRegistry() {
    }

    public static @Nullable HitboxDefinition get(Level level, Identifier model) {
        return (level.isClientSide() ? CLIENT : SERVER).all.get(model);
    }

    @Override
    protected Map<Identifier, HitboxDefinition> prepare(ResourceManager manager, ProfilerFiller profiler) {
        Map<Identifier, HitboxDefinition> out = new TreeMap<>();
        manager.listResources(FOLDER, i -> i.getPath().endsWith(END)).forEach((file, resource) -> {
            String p = file.getPath();
            Identifier id = file.withPath(p.substring(FOLDER.length() + 1, p.length() - END.length()));
            try (Reader r = resource.openAsReader()) {
                out.put(id, HitboxDefinition.parse(id.toString(), JsonParser.parseReader(r)));
            } catch (IOException | JsonParseException | ModelFormatException e) {
                ModelEngine.LOGGER.error("Hitboxes of {} from pack '{}' cannot be used: {}", id, resource.sourcePackId(), e.getMessage());
            }
        });
        return out;
    }

    @Override
    protected void apply(Map<Identifier, HitboxDefinition> next, ResourceManager manager, ProfilerFiller profiler) {
        all = Map.copyOf(next);
        ModelEngine.LOGGER.info("Loaded hitboxes of {} models ({})", next.size(), this == CLIENT ? "client" : "server");
    }
}
