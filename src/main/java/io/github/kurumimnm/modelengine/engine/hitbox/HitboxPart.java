package io.github.kurumimnm.modelengine.engine.hitbox;

import net.minecraft.network.syncher.SynchedEntityData;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.Explosion;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import net.neoforged.neoforge.entity.PartEntity;
import org.jspecify.annotations.Nullable;

/** One box of a model. The game finds it like any entity; everything that happens to it is passed on to the owner. */
public final class HitboxPart extends PartEntity<Entity> {
    /** Out of everybody's reach, for a part that is not there at the moment. */
    private static final AABB NOWHERE = new AABB(0, -1e6, 0, 0, -1e6, 0);

    private final Hittable target;
    private String name = "";
    private double halfX;
    private double height;
    private double halfZ;
    private boolean present;

    HitboxPart(Entity owner, Hittable target) {
        super(owner);
        this.target = target;
        noPhysics = true;
        setBoundingBox(NOWHERE);
    }

    /** Name of the bone it follows. */
    public String partName() {
        return name;
    }

    /** False while this part of the model is hidden or has no size. */
    public boolean isPresent() {
        return present;
    }

    void place(String name, double x, double y, double z, double halfX, double height, double halfZ) {
        this.name = name;
        this.halfX = halfX;
        this.height = height;
        this.halfZ = halfZ;
        boolean was = present;
        present = true;
        if (was) {
            setOldPosAndRot();
        }
        setPos(x, y, z);
        if (!was) {
            setOldPosAndRot();
        }
    }

    void vanish() {
        present = false;
        setBoundingBox(NOWHERE);
    }

    @Override
    protected AABB makeBoundingBox(Vec3 p) {
        return present ? new AABB(p.x - halfX, p.y, p.z - halfZ, p.x + halfX, p.y + height, p.z + halfZ) : NOWHERE;
    }

    @Override
    public boolean isPickable() {
        return present && getParent().isAlive();
    }

    @Override
    public boolean isAlive() {
        return present && getParent().isAlive();
    }

    @Override
    public boolean hurtServer(ServerLevel level, DamageSource source, float damage) {
        return !isInvulnerableToBase(source) && target.hurtPart(level, name, source, damage);
    }

    @Override
    public InteractionResult interact(Player player, InteractionHand hand, Vec3 location) {
        return getParent().interact(player, hand, location);
    }

    /** Knockback of weapons, for example. */
    @Override
    public void push(double x, double y, double z) {
        getParent().push(x, y, z);
    }

    @Override
    public void igniteForTicks(int ticks) {
        getParent().igniteForTicks(ticks);
    }

    /** The owner feels it already; once is enough. */
    @Override
    public boolean ignoreExplosion(Explosion explosion) {
        return true;
    }

    @Override
    public boolean is(Entity other) {
        return this == other || getParent() == other;
    }

    @Override
    public @Nullable ItemStack getPickResult() {
        return getParent().getPickResult();
    }

    @Override
    public boolean shouldBeSaved() {
        return false;
    }

    @Override
    protected void defineSynchedData(SynchedEntityData.Builder builder) {
    }

    @Override
    protected void readAdditionalSaveData(ValueInput input) {
    }

    @Override
    protected void addAdditionalSaveData(ValueOutput output) {
    }
}
