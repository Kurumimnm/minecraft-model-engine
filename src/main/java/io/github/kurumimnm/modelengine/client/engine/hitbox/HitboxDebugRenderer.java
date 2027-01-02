package io.github.kurumimnm.modelengine.client.engine.hitbox;

import io.github.kurumimnm.modelengine.engine.hitbox.HitboxPart;
import io.github.kurumimnm.modelengine.engine.hitbox.Hittable;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.components.debug.DebugScreenEntries;
import net.minecraft.client.renderer.culling.Frustum;
import net.minecraft.client.renderer.debug.DebugRenderer;
import net.minecraft.gizmos.GizmoStyle;
import net.minecraft.gizmos.Gizmos;
import net.minecraft.util.debug.DebugValueAccess;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.phys.Vec3;

/** Shows the parts together with the hitboxes of the game (F3+B), which draws those of the dragon only. */
public final class HitboxDebugRenderer implements DebugRenderer.SimpleDebugRenderer {
    private static final int GREEN = 0xFF40FF00;
    private final Minecraft minecraft;

    public HitboxDebugRenderer(Minecraft minecraft) {
        this.minecraft = minecraft;
    }

    @Override
    public void emitGizmos(double camX, double camY, double camZ, DebugValueAccess values, Frustum frustum, float partialTicks) {
        if (minecraft.level == null || !minecraft.debugEntries.isCurrentlyEnabled(DebugScreenEntries.ENTITY_HITBOXES)) {
            return;
        }
        for (Entity e : minecraft.level.entitiesForRendering()) {
            if (e instanceof Hittable h && !e.isInvisible()) {
                float partial = minecraft.getDeltaTracker().getGameTimeDeltaPartialTick(!minecraft.level.tickRateManager().isEntityFrozen(e));
                for (HitboxPart p : h.hitboxes().parts()) {
                    Vec3 offset = p.getPosition(partial).subtract(p.position());
                    if (p.isPresent() && frustum.isVisible(p.getBoundingBox())) {
                        Gizmos.cuboid(p.getBoundingBox().move(offset), GizmoStyle.stroke(GREEN));
                    }
                }
            }
        }
    }
}
