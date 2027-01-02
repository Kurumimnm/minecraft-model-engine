package io.github.kurumimnm.modelengine.client.engine.vfx;

import com.mojang.blaze3d.vertex.PoseStack;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.client.ClientConfig;
import io.github.kurumimnm.modelengine.client.engine.render.ModelEntityRenderer;
import io.github.kurumimnm.modelengine.client.engine.render.ModelInstance;
import io.github.kurumimnm.modelengine.client.engine.render.RenderStats;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Cue;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Start;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Stop;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import io.github.kurumimnm.modelengine.engine.hitbox.ModelHitboxes;
import io.github.kurumimnm.modelengine.engine.vfx.Anchor;
import io.github.kurumimnm.modelengine.engine.vfx.EffectClock;
import io.github.kurumimnm.modelengine.engine.vfx.EffectDefinition;
import io.github.kurumimnm.modelengine.engine.vfx.EffectInstance;
import io.github.kurumimnm.modelengine.engine.vfx.Figure;
import io.github.kurumimnm.modelengine.engine.vfx.Quads;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.minecraft.client.Minecraft;
import net.minecraft.client.multiplayer.ClientLevel;
import net.minecraft.client.renderer.culling.Frustum;
import net.minecraft.client.renderer.entity.EntityRenderer;
import net.minecraft.resources.Identifier;
import net.minecraft.util.ARGB;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.neoforge.client.event.ClientTickEvent;
import net.neoforged.neoforge.client.event.ExtractLevelRenderStateEvent;
import net.neoforged.neoforge.client.event.RegisterRenderPipelinesEvent;
import net.neoforged.neoforge.client.event.RenderGuiEvent;
import net.neoforged.neoforge.client.event.SubmitCustomGeometryEvent;
import net.neoforged.neoforge.client.event.ViewportEvent;
import net.neoforged.neoforge.client.network.event.RegisterClientPayloadHandlersEvent;
import org.joml.Quaternionf;
import org.joml.Vector3d;
import org.jspecify.annotations.Nullable;

/**
 * Everything the server told this client to show. Messages may come late, twice or in the middle; the picture goes
 * by the game time and not by when a message arrived. Render thread only.
 */
public final class Performances {
    private static final double BLEND = 3;
    /** Ticks to wait for an entity whose message overtook it. */
    private static final int PATIENCE = 40;

    private static final class Performance {
        final Start start;
        final EffectInstance[] effects;
        final EffectDefinition[] definitions;
        double stopped = Double.POSITIVE_INFINITY;
        boolean seen;
        @Nullable Vector3d target;

        Performance(Start start) {
            this.start = start;
            effects = new EffectInstance[start.cues().size()];
            definitions = new EffectDefinition[effects.length];
        }
    }

    private static final Map<Long, Performance> RUNNING = new LinkedHashMap<>();
    /** Ended ones, so that a late copy of a message cannot bring them back. */
    private static final Map<Long, Boolean> ENDED = new LinkedHashMap<>() {
        @Override
        protected boolean removeEldestEntry(Map.Entry<Long, Boolean> eldest) {
            return size() > 512;
        }
    };
    private static final EffectClock CLOCK = new EffectClock();
    private static final Map<Quads.Look, Quads> DRAWN = new HashMap<>();
    private static @Nullable ClientLevel level;
    private static long ticks;

    private Performances() {
    }

    public static void register(IEventBus modBus, IEventBus bus) {
        modBus.addListener(RegisterRenderPipelinesEvent.class, VfxRenderTypes::register);
        modBus.addListener(RegisterClientPayloadHandlersEvent.class, e -> {
            e.register(Start.TYPE, (p, c) -> start(p));
            e.register(Stop.TYPE, (p, c) -> stop(p.id()));
        });
        bus.addListener(ClientTickEvent.Post.class, e -> {
            if (isRunning()) {
                ticks++;
            }
        });
        bus.addListener(ExtractLevelRenderStateEvent.class, e -> extract(e.getLevel(),
                e.getDeltaTracker().getGameTimeDeltaPartialTick(false), e.getCamera().position(), e.getCamera().rotation(), e.getFrustum()));
        bus.addListener(SubmitCustomGeometryEvent.class, Performances::submit);
        bus.addListener(ViewportEvent.ComputeCameraAngles.class, Performances::shake);
        bus.addListener(RenderGuiEvent.Pre.class, Performances::flash);
    }

    private static boolean isRunning() {
        Minecraft mc = Minecraft.getInstance();
        return mc.level != null && !mc.isPaused() && mc.level.tickRateManager().runsNormally();
    }

    /** Shows something. A second copy of the same message changes nothing. */
    public static void start(Start start) {
        checkLevel();
        if (!RUNNING.containsKey(start.id()) && !ENDED.containsKey(start.id())) {
            RUNNING.put(start.id(), new Performance(start));
        }
    }

    /** Breaks it off, also if its start has not arrived yet. */
    public static void stop(long id) {
        checkLevel();
        Performance p = RUNNING.get(id);
        if (p == null) {
            ENDED.put(id, true);
        } else {
            p.stopped = Math.min(p.stopped, now(1));
        }
    }

    /** How many performances are being shown. */
    public static int count() {
        checkLevel();
        return RUNNING.size();
    }

    private static void checkLevel() {
        ClientLevel now = Minecraft.getInstance().level;
        if (now != level) {
            level = now;
            RUNNING.clear();
            ENDED.clear();
            DRAWN.clear();
            CLOCK.reset();
        }
    }

    /** Ticks, on the scale of the server's game time. */
    private static double now(float partialTick) {
        return level == null ? 0 : CLOCK.update(level.getGameTime() + partialTick, ticks + partialTick, isRunning());
    }

    /** Lays the clips of running timelines over what the entity does by itself. */
    public static void animate(Entity entity, ModelInstance model, float partialTick) {
        checkLevel();
        double now = Double.NaN;
        for (Performance p : RUNNING.values()) {
            if (p.start.owner() != entity.getId()) {
                continue;
            }
            now = Double.isNaN(now) ? now(partialTick) : now;
            double end = Math.min(p.stopped, p.start.startTime() + p.start.durationTicks());
            float leaving = (float) Math.clamp((end + BLEND - now) / BLEND, 0, 1);
            for (Cue c : p.start.cues()) {
                double since = now - p.start.startTime() - c.tick();
                if (!c.animation() || since < 0 || p.start.startTime() + c.tick() > p.stopped) {
                    continue;
                }
                AnimationClip clip = model.model().clips().get(c.name());
                if (clip != null) {
                    float weight = Math.min(leaving, (float) Math.min(1, since / BLEND));
                    if (weight > 0) {
                        clip.sample(since / 20, weight * weight * (3 - 2 * weight), model.pose());
                    }
                }
            }
        }
    }

    /** The clip that a timeline shows on an entity now, or null. */
    public static ModelHitboxes.@Nullable Playing playing(Entity entity) {
        checkLevel();
        for (Performance p : RUNNING.values()) {
            if (p.start.owner() == entity.getId() && p.stopped == Double.POSITIVE_INFINITY) {
                return Timelines.playing(p.start, now(1));
            }
        }
        return null;
    }

    private static void extract(ClientLevel current, float partialTick, Vec3 camera, Quaternionf rotation, Frustum frustum) {
        checkLevel();
        // the buffers are kept: effects need about as much room in the next frame
        DRAWN.values().forEach(q -> q.vertices = 0);
        if (RUNNING.isEmpty()) {
            return;
        }
        long begin = RenderStats.begin();
        double now = now(partialTick);
        BlockSurroundings world = new BlockSurroundings(current);
        EffectInstance.View view = new EffectInstance.View(camera.x, camera.y, camera.z, rotation,
                ClientConfig.PARTICLES.get().floatValue());
        for (Performance p : List.copyOf(RUNNING.values())) {
            show(p, current, partialTick, now, view, world, frustum);
        }
        RenderStats.end(RenderStats.Phase.EFFECTS, begin);
    }

    private static void show(Performance p, ClientLevel current, float partialTick, double now, EffectInstance.View view,
                             BlockSurroundings world, Frustum frustum) {
        Start s = p.start;
        Entity owner = s.owner() < 0 ? null : current.getEntity(s.owner());
        if (s.owner() >= 0 && owner == null) {
            // gone from this client; if it comes back, the server sends the message again
            if (p.seen || now > s.startTime() + PATIENCE) {
                RUNNING.remove(s.id());
            }
            return;
        }
        p.seen = true;
        p.target = target(s.target(), current, partialTick, p.target);
        boolean alive = now < Math.min(p.stopped, s.startTime() + s.durationTicks()) + BLEND;
        for (int i = 0; i < p.effects.length; i++) {
            Cue c = s.cues().get(i);
            double at = s.startTime() + c.tick();
            if (c.animation() || at > p.stopped) {
                continue;
            }
            if (now < at) {
                alive = true;
                continue;
            }
            EffectDefinition d = EffectRegistry.INSTANCE.get(Identifier.parse(c.name()));
            if (d == null) {
                continue;
            }
            if (p.definitions[i] != d) {
                p.definitions[i] = d;
                p.effects[i] = p.effects[i] == null ? new EffectInstance(d, s.seed() + i, at / 20) : p.effects[i].with(d);
            }
            EffectInstance e = p.effects[i];
            Anchor a = owner == null ? new Anchor(s.position().x, s.position().y, s.position().z, facing(s.yaw()), 1)
                    : anchor(owner, c.socket(), partialTick);
            if (owner == null) {
                // it has always been here, also before this client came
                e.follow(at / 20, a);
            }
            if (now >= p.stopped) {
                e.stop(p.stopped / 20);
            }
            if (e.isOver(now / 20)) {
                continue;
            }
            alive = true;
            e.follow(now / 20, a);
            if (owner != null) {
                e.leave(now / 20, () -> figure(owner, partialTick));
            }
            double[] b = e.bounds();
            if (frustum.isVisible(new AABB(b[0], b[1], b[2], b[3], b[4], b[5]))) {
                e.draw(now / 20, p.target, view, world, DRAWN);
            }
        }
        if (!alive) {
            RUNNING.remove(s.id());
            ENDED.put(s.id(), true);
        }
    }

    /** Models look along -Z, entities at yaw 0 along +Z. */
    private static Quaternionf facing(float yaw) {
        return new Quaternionf().rotationY((float) Math.toRadians(180 - yaw));
    }

    @SuppressWarnings("unchecked")
    private static <T extends Entity> Anchor anchor(T entity, @Nullable String socket, float partialTick) {
        EntityRenderer<? super T, ?> renderer = Minecraft.getInstance().getEntityRenderDispatcher().getRenderer(entity);
        if (socket != null && renderer instanceof ModelEntityRenderer<?> m) {
            // safe: this is the renderer registered for this very entity
            Anchor a = ((ModelEntityRenderer<? super T>) m).anchor(entity, socket, partialTick);
            if (a != null) {
                return a;
            }
        }
        Vec3 p = entity.getPosition(partialTick);
        return new Anchor(p.x, p.y, p.z, facing(entity.getViewYRot(partialTick)), 1);
    }

    /** The owner as it is drawn now, or null when it has no engine model. */
    @SuppressWarnings("unchecked")
    private static <T extends Entity> @Nullable Figure figure(T entity, float partialTick) {
        EntityRenderer<? super T, ?> renderer = Minecraft.getInstance().getEntityRenderDispatcher().getRenderer(entity);
        return renderer instanceof ModelEntityRenderer<?> m ? ((ModelEntityRenderer<? super T>) m).figure(entity, partialTick) : null;
    }

    /** The middle of the entity aimed at; if it vanishes, the last place it was seen. */
    private static @Nullable Vector3d target(Target t, ClientLevel current, float partialTick, @Nullable Vector3d last) {
        Entity e = t.entity() < 0 ? null : current.getEntity(t.entity());
        if (e != null) {
            Vec3 p = e.getPosition(partialTick);
            return new Vector3d(p.x, p.y + e.getBbHeight() / 2, p.z);
        }
        return last != null ? last : t.position() == null ? null
                : new Vector3d(t.position().x, t.position().y, t.position().z);
    }

    private static void submit(SubmitCustomGeometryEvent event) {
        PoseStack stack = event.getPoseStack();
        DRAWN.forEach((look, q) -> {
            if (q.vertices > 0) {
                event.getSubmitNodeCollector().submitCustomGeometry(stack, VfxRenderTypes.of(look), (pose, out) -> {
                    RenderStats.count(0, 1, q.vertices);
                    for (int i = 0; i < q.vertices; i++) {
                        int k = i * 5;
                        out.addVertex(pose, q.data[k], q.data[k + 1], q.data[k + 2]).setUv(q.data[k + 3], q.data[k + 4])
                                .setColor(q.colours[i]);
                    }
                });
            }
        });
    }

    private static List<EffectInstance> effects() {
        List<EffectInstance> out = new ArrayList<>();
        for (Performance p : RUNNING.values()) {
            for (EffectInstance e : p.effects) {
                if (e != null) {
                    out.add(e);
                }
            }
        }
        return out;
    }

    private static void shake(ViewportEvent.ComputeCameraAngles event) {
        checkLevel();
        float strength = ClientConfig.CAMERA_SHAKE.get().floatValue();
        if (RUNNING.isEmpty() || strength <= 0) {
            return;
        }
        float[] sum = new float[3];
        Vec3 p = event.getCamera().position();
        for (EffectInstance e : effects()) {
            e.shake(CLOCK.now() / 20, p.x, p.y, p.z, sum);
        }
        event.setYaw(event.getYaw() + sum[0] * strength);
        event.setPitch(event.getPitch() + sum[1] * strength);
        event.setRoll(event.getRoll() + sum[2] * strength);
    }

    private static void flash(RenderGuiEvent.Pre event) {
        checkLevel();
        float strength = ClientConfig.FLASH.get().floatValue();
        if (RUNNING.isEmpty() || strength <= 0) {
            return;
        }
        Vec3 p = Minecraft.getInstance().gameRenderer.mainCamera().position();
        int best = 0;
        for (EffectInstance e : effects()) {
            int c = e.flash(CLOCK.now() / 20, p.x, p.y, p.z);
            best = ARGB.alpha(c) > ARGB.alpha(best) ? c : best;
        }
        int alpha = Math.round(ARGB.alpha(best) * strength);
        if (alpha > 0) {
            event.getGuiGraphics().fill(0, 0, event.getGuiGraphics().guiWidth(), event.getGuiGraphics().guiHeight(),
                    ARGB.color(alpha, best));
        }
    }
}
