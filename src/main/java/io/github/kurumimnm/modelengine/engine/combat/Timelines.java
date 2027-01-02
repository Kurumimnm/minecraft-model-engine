package io.github.kurumimnm.modelengine.engine.combat;

import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Cue;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Start;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Stop;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Place;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Type;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.level.Level;
import net.minecraft.world.phys.Vec3;
import net.neoforged.bus.api.EventPriority;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.neoforge.event.entity.EntityLeaveLevelEvent;
import net.neoforged.neoforge.event.entity.living.LivingDeathEvent;
import net.neoforged.neoforge.event.entity.player.PlayerEvent;
import net.neoforged.neoforge.event.server.ServerStoppedEvent;
import net.neoforged.neoforge.event.tick.LevelTickEvent;
import net.neoforged.neoforge.network.PacketDistributor;
import org.jspecify.annotations.Nullable;

/**
 * Runs timelines on the server and tells the clients what to show. What a damage window means is up to the caller's
 * listener; this class hurts nobody. Server thread only.
 */
public final class Timelines {
    /** Blocks within which players hear about effects at a fixed place. */
    private static final double RANGE = 128;

    /** A started timeline. */
    public static final class Running {
        private final ServerLevel level;
        private final Entity owner;
        private final TimelineRun run;
        private final Start start;
        private final List<Fixed> fixed;

        private Running(ServerLevel level, Entity owner, TimelineRun run, Start start, List<Fixed> fixed) {
            this.fixed = fixed;
            this.level = level;
            this.owner = owner;
            this.run = run;
            this.start = start;
        }

        public TimelineRun run() {
            return run;
        }

        /** Breaks it off: closes the damage windows, fades the pictures. */
        public void interrupt() {
            if (!run.isEnded()) {
                run.interrupt();
                PacketDistributor.sendToPlayersTrackingEntityAndSelf(owner, new Stop(start.id()));
                fixed.forEach(Fixed::stop);
            }
        }
    }

    /** An effect at a place, for everybody who is or comes near while it lasts. */
    public static final class Fixed {
        private final ServerLevel level;
        private final Start start;
        private final Set<UUID> told = new HashSet<>();
        private boolean over;

        private Fixed(ServerLevel level, Start start) {
            this.level = level;
            this.start = start;
        }

        public void stop() {
            if (!over) {
                over = true;
                for (ServerPlayer p : level.players()) {
                    if (told.contains(p.getUUID())) {
                        PacketDistributor.sendToPlayer(p, new Stop(start.id()));
                    }
                }
            }
        }

        private void tick() {
            if (level.getGameTime() - start.startTime() >= start.durationTicks()) {
                over = true;
                return;
            }
            Set<UUID> near = new HashSet<>();
            for (ServerPlayer p : level.players()) {
                if (p.position().distanceToSqr(start.position()) < RANGE * RANGE) {
                    near.add(p.getUUID());
                    if (told.add(p.getUUID())) {
                        PacketDistributor.sendToPlayer(p, start);
                    }
                }
            }
            // whoever left the level has forgotten it and must be told again; staying near the edge does no harm
            told.removeIf(u -> !near.contains(u) && level.getPlayerByUUID(u) == null);
        }
    }

    private static final List<Running> RUNNING = new ArrayList<>();
    private static final List<Fixed> FIXED = new ArrayList<>();
    private static long lastId;

    private Timelines() {
    }

    public static void register(IEventBus bus) {
        bus.addListener(LevelTickEvent.Post.class, e -> {
            if (e.getLevel() instanceof ServerLevel level) {
                tick(level);
            }
        });
        bus.addListener(PlayerEvent.StartTracking.class, e -> {
            Running r = of(e.getTarget());
            if (r != null && e.getEntity() instanceof ServerPlayer player) {
                PacketDistributor.sendToPlayer(player, r.start);
            }
        });
        // last, because others may still save the entity
        bus.addListener(EventPriority.LOWEST, LivingDeathEvent.class, e -> interrupt(e.getEntity()));
        bus.addListener(EntityLeaveLevelEvent.class, e -> interrupt(e.getEntity()));
        bus.addListener(ServerStoppedEvent.class, e -> {
            RUNNING.clear();
            FIXED.clear();
        });
    }

    /**
     * Starts a timeline for an entity; one that is still running there is interrupted. Events of tick 0 are reported
     * before this returns.
     *
     * @return null when there is no such timeline, which is logged
     */
    public static @Nullable Running start(Entity owner, Identifier timeline, Target target, TimelineRun.Listener listener) {
        TimelineDefinition d = TimelineRegistry.INSTANCE.get(timeline);
        if (d == null) {
            ModelEngine.LOGGER.error("Timeline {} does not exist", timeline);
            return null;
        }
        if (!(owner.level() instanceof ServerLevel level)) {
            throw new IllegalStateException("timelines run on the server");
        }
        interrupt(owner);
        long now = level.getGameTime();
        long seed = level.getRandom().nextLong();
        List<Cue> cues = new ArrayList<>();
        for (Event e : d.events()) {
            if (e.type() == Type.ANIMATION) {
                cues.add(new Cue(e.tick(), true, e.name(), null));
            } else if (e.type() == Type.VFX && e.place() == Place.FOLLOW) {
                cues.add(new Cue(e.tick(), false, e.name(), e.socket()));
            }
        }
        Start start = new Start(++lastId, now, d.durationTicks(), seed, owner.getId(), Vec3.ZERO, 0, target, cues);
        List<Fixed> fixed = new ArrayList<>();
        TimelineRun run = new TimelineRun(d, new TimelineRun.Listener() {
            @Override
            public void event(Event e) {
                if (e.type() == Type.VFX && e.place() != Place.FOLLOW) {
                    Vec3 at = e.place() == Place.SELF ? owner.position() : position(level, target);
                    if (at != null) {
                        fixed.add(play(level, at, owner.getYRot(), Identifier.parse(e.name()), e.durationTicks(),
                                seed + e.tick(), target));
                    }
                }
                listener.event(e);
            }

            @Override
            public void ended(boolean interrupted) {
                listener.ended(interrupted);
            }
        });
        Running running = new Running(level, owner, run, start, fixed);
        RUNNING.add(running);
        PacketDistributor.sendToPlayersTrackingEntityAndSelf(owner, start);
        run.advance(0);
        return running;
    }

    /** Shows one effect at a place. Its front looks the way an entity with that yaw does. */
    public static Fixed play(ServerLevel level, Vec3 position, float yaw, Identifier effect, int durationTicks, long seed,
                             Target target) {
        Fixed f = new Fixed(level, new Start(++lastId, level.getGameTime(), durationTicks, seed, -1, position, yaw, target,
                List.of(new Cue(0, false, effect.toString(), null))));
        FIXED.add(f);
        f.tick();
        return f;
    }

    public static @Nullable Running of(Entity owner) {
        for (Running r : RUNNING) {
            if (r.owner == owner && !r.run.isEnded()) {
                return r;
            }
        }
        return null;
    }

    /** The clip that the timeline of an entity shows now, or null. */
    public static ModelHitboxes.@Nullable Playing playing(Entity owner) {
        Running r = of(owner);
        return r == null ? null : playing(r.start, owner.level().getGameTime());
    }

    /** The clip that began last. Both sides go by this. */
    public static ModelHitboxes.@Nullable Playing playing(Start start, double now) {
        Cue last = null;
        for (Cue c : start.cues()) {
            if (c.animation() && start.startTime() + c.tick() <= now && (last == null || c.tick() >= last.tick())) {
                last = c;
            }
        }
        return last == null || now >= start.startTime() + start.durationTicks() ? null
                : new ModelHitboxes.Playing(last.name(), (now - start.startTime() - last.tick()) / 20);
    }

    public static void interrupt(Entity owner) {
        Running r = of(owner);
        if (r != null) {
            r.interrupt();
        }
    }

    private static @Nullable Vec3 position(ServerLevel level, Target target) {
        Entity e = target.entity() < 0 ? null : level.getEntity(target.entity());
        return e != null ? e.position() : target.position();
    }

    private static void tick(Level level) {
        long now = level.getGameTime();
        // listeners may start and stop timelines
        for (Running r : List.copyOf(RUNNING)) {
            if (r.level == level) {
                r.run.advance(now - r.start.startTime());
            }
        }
        RUNNING.removeIf(r -> r.run.isEnded());
        for (Fixed f : List.copyOf(FIXED)) {
            if (f.level == level && !f.over) {
                f.tick();
            }
        }
        FIXED.removeIf(f -> f.over);
    }
}
