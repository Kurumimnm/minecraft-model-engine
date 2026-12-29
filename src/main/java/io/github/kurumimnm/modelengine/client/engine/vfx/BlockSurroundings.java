package io.github.kurumimnm.modelengine.client.engine.vfx;

import io.github.kurumimnm.modelengine.engine.vfx.Surroundings;
import net.minecraft.core.BlockPos;
import net.minecraft.util.Mth;
import net.minecraft.world.level.ClipContext;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.Vec3;
import net.minecraft.world.phys.shapes.CollisionContext;
import net.minecraft.world.phys.shapes.VoxelShape;

/** The loaded blocks of a level. */
record BlockSurroundings(Level level) implements Surroundings {
    @Override
    public double free(double x, double y, double z, double dx, double dy, double dz, double length) {
        Vec3 from = new Vec3(x, y, z);
        HitResult hit = level.clip(new ClipContext(from, from.add(dx * length, dy * length, dz * length),
                ClipContext.Block.VISUAL, ClipContext.Fluid.NONE, CollisionContext.empty()));
        return hit.getType() == HitResult.Type.MISS ? length : hit.getLocation().distanceTo(from);
    }

    @Override
    public void tops(double x0, double z0, double x1, double z1, double low, double high, Top out) {
        BlockPos.MutableBlockPos pos = new BlockPos.MutableBlockPos();
        for (int x = Mth.floor(x0); x <= Mth.floor(x1); x++) {
            for (int z = Mth.floor(z0); z <= Mth.floor(z1); z++) {
                // downwards to the first surface: what lies below it is covered
                for (int y = Mth.floor(high); y >= Mth.floor(low) - 1; y--) {
                    BlockState state = level.getBlockState(pos.set(x, y, z));
                    VoxelShape shape = state.getCollisionShape(level, pos);
                    if (shape.isEmpty()) {
                        continue;
                    }
                    boolean covers = false;
                    for (AABB b : shape.toAabbs()) {
                        double top = y + b.maxY;
                        if (top <= high && top >= low) {
                            out.accept(x + b.minX, z + b.minZ, x + b.maxX, z + b.maxZ, top);
                        }
                        covers = true;
                    }
                    if (covers) {
                        break;
                    }
                }
            }
        }
    }
}
