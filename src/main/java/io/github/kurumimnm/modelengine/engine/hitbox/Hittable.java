package io.github.kurumimnm.modelengine.engine.hitbox;

import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.neoforged.neoforge.common.extensions.IEntityExtension;
import net.neoforged.neoforge.entity.PartEntity;

/** An entity that is hit where its model is. See {@link ModelHitboxes} for what the class has to do. */
public interface Hittable extends IEntityExtension {
    ModelHitboxes hitboxes();

    /** Somebody hit this part. Change the damage here for weak or armoured parts. */
    default boolean hurtPart(ServerLevel level, String part, DamageSource source, float damage) {
        return ((Entity) this).hurtServer(level, source, damage);
    }

    @Override
    default boolean isMultipartEntity() {
        return true;
    }

    @Override
    default PartEntity<?>[] getParts() {
        return hitboxes().parts();
    }
}
