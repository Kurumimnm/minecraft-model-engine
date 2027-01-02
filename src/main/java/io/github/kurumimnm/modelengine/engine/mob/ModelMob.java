package io.github.kurumimnm.modelengine.engine.mob;

import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition;
import io.github.kurumimnm.modelengine.engine.combat.TimelineRun;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.hitbox.Hittable;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import io.github.kurumimnm.modelengine.engine.sound.ModelSounds;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Holder;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.sounds.SoundEvent;
import net.minecraft.sounds.SoundSource;
import net.minecraft.util.Mth;
import net.minecraft.world.Difficulty;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityDimensions;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.Pose;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.entity.ai.attributes.Attribute;
import net.minecraft.world.entity.ai.attributes.AttributeInstance;
import net.minecraft.world.entity.ai.attributes.AttributeSupplier;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.entity.ai.control.FlyingMoveControl;
import net.minecraft.world.entity.ai.goal.FloatGoal;
import net.minecraft.world.entity.ai.goal.Goal;
import net.minecraft.world.entity.ai.goal.LookAtPlayerGoal;
import net.minecraft.world.entity.ai.goal.PanicGoal;
import net.minecraft.world.entity.ai.goal.RandomLookAroundGoal;
import net.minecraft.world.entity.ai.goal.WaterAvoidingRandomFlyingGoal;
import net.minecraft.world.entity.ai.goal.WaterAvoidingRandomStrollGoal;
import net.minecraft.world.entity.ai.goal.target.HurtByTargetGoal;
import net.minecraft.world.entity.ai.goal.target.NearestAttackableTargetGoal;
import net.minecraft.world.entity.ai.navigation.FlyingPathNavigation;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.storage.ValueInput;
import net.minecraft.world.level.storage.ValueOutput;
import net.minecraft.world.phys.Vec3;
import org.jspecify.annotations.Nullable;

/**
 * A mob that lives as its {@code mob.json} says: it walks about, looks at players, chases, strikes with the parts of its
 * model, is hurt where it is hit, and speaks. Everything can be overridden; without the file it only stands there.
 */
public class ModelMob extends PathfinderMob implements Hittable {
    private final ModelHitboxes hitboxes = new ModelHitboxes(this, null);
    private @Nullable MobDefinition settled;
    private boolean grown;
    private Timelines.@Nullable Running strike;

    public ModelMob(EntityType<? extends ModelMob> type, Level level) {
        super(type, level);
    }

    public static AttributeSupplier.Builder createAttributes() {
        return createMobAttributes().add(Attributes.ATTACK_DAMAGE).add(Attributes.FLYING_SPEED);
    }

    /** The model it wears, and whose files it goes by. By itself that is the one called like the entity. */
    public Identifier model() {
        return BuiltInRegistries.ENTITY_TYPE.getKey(getType());
    }

    public @Nullable MobDefinition definition() {
        return MobDefinition.get(level(), model());
    }

    @Override
    public ModelHitboxes hitboxes() {
        return hitboxes;
    }

    // ---------------------------------------------------------------- body

    @Override
    public boolean isPickable() {
        return !hitboxes.isReady() && super.isPickable();
    }

    @Override
    protected EntityDimensions getDefaultDimensions(Pose pose) {
        return ModelHitboxes.dimensions(this, model(), super.getDefaultDimensions(pose));
    }

    /** Steps for how fast and where to it moves. The renderer and the hitboxes both ask here. */
    public @Nullable Locomotion steps() {
        MobDefinition d = definition();
        if (d == null) {
            return null;
        }
        double speed = position().subtract(oldPosition()).horizontalDistance() * 20;
        boolean fast = isAggressive() || speed > (d.walkSpeed() + d.chaseSpeed()) / 2 && d.chaseSpeed() > d.walkSpeed() * 1.2;
        return d.clips().steps(fast, Mth.wrapDegrees(yBodyRot - yBodyRotO) > 0);
    }

    @Override
    public void tick() {
        MobDefinition d = definition();
        if (level() instanceof ServerLevel && d != settled) {
            settle(d);
        }
        super.tick();
        hitboxes.setModel(model());
        Locomotion s = steps();
        if (s == null) {
            hitboxes.tick((String) null, 0, 1);
        } else if (isDeadOrDying() && d != null && d.clips().death() != null) {
            hitboxes.tick(d.clips().death(), deathTime / 20.0, 1);
        } else {
            hitboxes.tick(s, 1);
        }
    }

    /** Takes over the numbers and the behaviour, at first and after /reload. */
    private void settle(@Nullable MobDefinition d) {
        settled = d;
        goalSelector.removeAllGoals(g -> true);
        targetSelector.removeAllGoals(g -> true);
        if (d == null) {
            return;
        }
        set(Attributes.MAX_HEALTH, d.health());
        set(Attributes.ATTACK_DAMAGE, d.damage());
        set(Attributes.ARMOR, d.armor());
        set(Attributes.KNOCKBACK_RESISTANCE, d.firmness());
        set(Attributes.FOLLOW_RANGE, d.sight());
        // every tick a mob accelerates by the square of this and keeps 0.546 of its speed on the ground, 0.91 in the air
        double speed = Math.sqrt(d.walkSpeed() / 20 * (d.flying() ? 0.09 : 0.454));
        set(Attributes.MOVEMENT_SPEED, speed);
        set(Attributes.FLYING_SPEED, speed);
        xpReward = d.experience();
        if (!grown) {
            grown = true;
            setHealth(getMaxHealth());
        }
        if (d.flying()) {
            moveControl = new FlyingMoveControl(this, 20, true);
            navigation = new FlyingPathNavigation(this, level());
        }
        behave(d, Math.sqrt(d.chaseSpeed() / d.walkSpeed()));
    }

    @Override
    public void travel(Vec3 input) {
        MobDefinition d = definition();
        if (d != null && d.flying()) {
            travelFlying(input, getSpeed());
        } else {
            super.travel(input);
        }
    }

    @Override
    protected void checkFallDamage(double ya, boolean onGround, BlockState onState, BlockPos pos) {
        MobDefinition d = definition();
        if (d == null || !d.flying()) {
            super.checkFallDamage(ya, onGround, onState, pos);
        }
    }

    private void set(Holder<Attribute> attribute, double value) {
        AttributeInstance i = getAttribute(attribute);
        if (i != null) {
            i.setBaseValue(value);
        }
    }

    /** The goals. @param hurry times the usual speed when it chases or flees */
    protected void behave(MobDefinition d, double hurry) {
        goalSelector.addGoal(0, new FloatGoal(this));
        if (d.kind() == MobDefinition.Kind.PASSIVE) {
            goalSelector.addGoal(1, new PanicGoal(this, hurry));
        } else {
            goalSelector.addGoal(2, new StrikeGoal(this, hurry));
            targetSelector.addGoal(1, new HurtByTargetGoal(this));
            if (d.kind() == MobDefinition.Kind.HOSTILE) {
                targetSelector.addGoal(2, new NearestAttackableTargetGoal<>(this, Player.class, true));
            }
        }
        goalSelector.addGoal(5, d.flying() ? new WaterAvoidingRandomFlyingGoal(this, 1) : new WaterAvoidingRandomStrollGoal(this, 1));
        goalSelector.addGoal(6, new LookAtPlayerGoal(this, Player.class, Math.min(d.sight(), 10), 0.05f));
        goalSelector.addGoal(7, new RandomLookAroundGoal(this));
    }

    // ---------------------------------------------------------------- fighting

    public boolean isStriking() {
        return strike != null && !strike.run().isEnded();
    }

    /** Plays an attack. Whoever its parts touch while its damage window is open is hurt once. */
    public void strike(MobDefinition.Attack attack) {
        if (!(level() instanceof ServerLevel level) || isStriking()) {
            return;
        }
        Set<Entity> done = new HashSet<>();
        Swing swing = new Swing(attack, done);
        LivingEntity at = getTarget();
        strike = Timelines.start(this, attack.timeline(), at == null ? Target.NONE : new Target(at.getId(), null), new TimelineRun.Listener() {
            @Override
            public void event(TimelineDefinition.Event e) {
                if (e.type() == TimelineDefinition.Type.DAMAGE_WINDOW_START) {
                    swings.add(swing);
                } else if (e.type() == TimelineDefinition.Type.DAMAGE_WINDOW_END) {
                    touch(level, swing);
                    swings.remove(swing);
                }
            }

            @Override
            public void ended(boolean interrupted) {
                swings.remove(swing);
            }
        });
    }

    private record Swing(MobDefinition.Attack attack, Set<Entity> done) {
    }

    private final List<Swing> swings = new ArrayList<>();

    @Override
    protected void customServerAiStep(ServerLevel level) {
        super.customServerAiStep(level);
        for (Swing s : List.copyOf(swings)) {
            touch(level, s);
        }
    }

    private void touch(ServerLevel level, Swing s) {
        for (Entity e : hitboxes.touching(s.attack::has, s.attack.extra())) {
            if (s.done.size() < 64 && hurts(e) && s.done.add(e)) {
                hit(level, e, s.attack);
            }
        }
    }

    /** Whether an attack that touches this hurts it: what it is after, and players. */
    protected boolean hurts(Entity e) {
        return e instanceof LivingEntity && e != this && (e == getTarget() || e instanceof Player) && !isAlliedTo(e);
    }

    /** One blow. Add fire, poison and the like here. */
    protected boolean hit(ServerLevel level, Entity e, MobDefinition.Attack attack) {
        AttributeInstance a = getAttribute(Attributes.ATTACK_DAMAGE);
        double usual = a.getBaseValue();
        a.setBaseValue(usual * attack.damage());
        try {
            return doHurtTarget(level, e);
        } finally {
            a.setBaseValue(usual);
        }
    }

    @Override
    public boolean hurtPart(ServerLevel level, String part, DamageSource source, float damage) {
        MobDefinition d = definition();
        return hurtServer(level, source, d == null ? damage : damage * d.weakness(part));
    }

    @Override
    protected void tickDeath() {
        MobDefinition d = definition();
        float seconds = d == null || d.clips().death() == null ? 1 : d.clips().deathSeconds();
        deathTime++;
        if (deathTime >= seconds * 20 && level() instanceof ServerLevel level && !isRemoved()) {
            level.broadcastEntityEvent(this, (byte) 60);
            remove(RemovalReason.KILLED);
        }
    }

    // ---------------------------------------------------------------- the rest

    private boolean isHostile() {
        MobDefinition d = definition();
        return d != null && d.kind() == MobDefinition.Kind.HOSTILE;
    }

    @Override
    public void checkDespawn() {
        if (isHostile() && level().getDifficulty() == Difficulty.PEACEFUL) {
            discard();
        } else {
            super.checkDespawn();
        }
    }

    @Override
    public boolean removeWhenFarAway(double distanceToClosestPlayer) {
        return isHostile();
    }

    @Override
    public SoundSource getSoundSource() {
        return isHostile() ? SoundSource.HOSTILE : SoundSource.NEUTRAL;
    }

    @Override
    protected @Nullable SoundEvent getAmbientSound() {
        return ModelSounds.voice(level(), model(), "ambient");
    }

    @Override
    protected @Nullable SoundEvent getHurtSound(DamageSource source) {
        SoundEvent own = ModelSounds.voice(level(), model(), "hurt");
        return own == null ? super.getHurtSound(source) : own;
    }

    @Override
    protected @Nullable SoundEvent getDeathSound() {
        SoundEvent own = ModelSounds.voice(level(), model(), "death");
        return own == null ? super.getDeathSound() : own;
    }

    @Override
    protected void playAttackSound() {
    }

    @Override
    protected void addAdditionalSaveData(ValueOutput output) {
        super.addAdditionalSaveData(output);
        output.putBoolean("model_engine_grown", grown);
    }

    @Override
    protected void readAdditionalSaveData(ValueInput input) {
        super.readAdditionalSaveData(input);
        grown = input.getBooleanOr("model_engine_grown", false);
    }

    /** Goes after its target and strikes when it is near enough. */
    static final class StrikeGoal extends Goal {
        private final ModelMob mob;
        private final double hurry;
        private int path;
        private int rest;

        StrikeGoal(ModelMob mob, double hurry) {
            this.mob = mob;
            this.hurry = hurry;
            setFlags(EnumSet.of(Flag.MOVE, Flag.LOOK));
        }

        @Override
        public boolean canUse() {
            LivingEntity t = mob.getTarget();
            return t != null && t.isAlive() && mob.canAttack(t);
        }

        @Override
        public boolean requiresUpdateEveryTick() {
            return true;
        }

        @Override
        public void start() {
            mob.setAggressive(true);
            path = 0;
        }

        @Override
        public void stop() {
            mob.setAggressive(false);
            mob.getNavigation().stop();
        }

        /** Blocks between the boxes of both, as seen from above and from the side. */
        private static double gap(LivingEntity a, LivingEntity b) {
            var p = a.getBoundingBox();
            var q = b.getBoundingBox();
            double x = Math.max(0, Math.max(p.minX - q.maxX, q.minX - p.maxX));
            double y = Math.max(0, Math.max(p.minY - q.maxY, q.minY - p.maxY));
            double z = Math.max(0, Math.max(p.minZ - q.maxZ, q.minZ - p.maxZ));
            return Math.sqrt(x * x + y * y + z * z);
        }

        @Override
        public void tick() {
            LivingEntity t = mob.getTarget();
            MobDefinition d = mob.definition();
            if (t == null || d == null) {
                return;
            }
            mob.getLookControl().setLookAt(t, 30, 30);
            rest--;
            if (mob.isStriking()) {
                rest = d.cooldown();
                mob.getNavigation().stop();
                return;
            }
            double gap = gap(mob, t);
            List<MobDefinition.Attack> near = d.attacks().stream().filter(a -> gap <= a.reach()).toList();
            boolean facing = Math.abs(Mth.wrapDegrees((float) Math.toDegrees(Math.atan2(t.getZ() - mob.getZ(), t.getX() - mob.getX())) - 90 - mob.yBodyRot)) < 40;
            if (d.attacks().isEmpty() ? gap < 0.6 : !near.isEmpty()) {
                mob.getNavigation().stop();
                if (!facing) {
                    // turns on the spot: the body of a mob follows its head only when it walks or after a while
                    float to = (float) Math.toDegrees(Math.atan2(t.getZ() - mob.getZ(), t.getX() - mob.getX())) - 90;
                    mob.setYRot(Mth.approachDegrees(mob.getYRot(), to, 12));
                    mob.yBodyRot = mob.getYRot();
                } else if (rest <= 0 && mob.getSensing().hasLineOfSight(t)) {
                    rest = d.cooldown();
                    if (near.isEmpty()) {
                        mob.doHurtTarget(getServerLevel(mob), t);
                    } else {
                        mob.strike(near.get(mob.getRandom().nextInt(near.size())));
                    }
                }
            } else if (--path <= 0) {
                path = 4 + mob.getRandom().nextInt(7);
                mob.getNavigation().moveTo(t, hurry);
            }
        }
    }
}
