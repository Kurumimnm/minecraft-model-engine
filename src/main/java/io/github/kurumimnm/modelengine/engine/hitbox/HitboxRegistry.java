package io.github.kurumimnm.modelengine.engine.hitbox;

import io.github.kurumimnm.modelengine.engine.model.ModelFiles;
import net.minecraft.resources.Identifier;
import net.minecraft.world.level.Level;
import org.jspecify.annotations.Nullable;

/**
 * Hitboxes from {@code <namespace>/model_engine/<model>/hitbox.json}. The server decides about hits and reads
 * {@code data/}; a client finds what the crosshair is on and reads the same file below {@code assets/}.
 */
public final class HitboxRegistry {
    public static final ModelFiles<HitboxDefinition> SERVER = new ModelFiles<>("hitbox", "hitboxes (server)", HitboxDefinition::parse);
    public static final ModelFiles<HitboxDefinition> CLIENT = new ModelFiles<>("hitbox", "hitboxes (client)", HitboxDefinition::parse);

    private HitboxRegistry() {
    }

    public static @Nullable HitboxDefinition get(Level level, Identifier model) {
        return (level.isClientSide() ? CLIENT : SERVER).get(model);
    }
}
