package io.github.kurumimnm.modelengine.testmod;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.client.ClientConfig;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRegistry;
import io.github.kurumimnm.modelengine.client.engine.render.RenderStats;
import io.github.kurumimnm.modelengine.client.engine.vfx.EffectRegistry;
import io.github.kurumimnm.modelengine.client.engine.vfx.Performances;
import io.github.kurumimnm.modelengine.engine.combat.TimelineRegistry;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.TitleScreen;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;
import net.minecraft.client.renderer.state.level.CameraRenderState;
import net.minecraft.world.entity.Entity;
import net.neoforged.neoforge.client.event.RenderFrameEvent;
import net.neoforged.neoforge.client.event.RenderLevelStageEvent;
import net.neoforged.neoforge.client.event.ViewportEvent;
import net.neoforged.neoforge.common.NeoForge;

/**
 * Plays a text file of steps in a singleplayer world and closes the game. Each picture gets a json file with the
 * camera matrices, so an outside program can work out what should be visible.
 * <pre>
 * /command             run on the server
 * camera x y z yaw pitch
 * frames n             wait
 * seconds n            wait
 * shot name
 * packs [name ...]     enable exactly these folders of resourcepacks/, and reload
 * leave                disconnect
 * join host:port
 * expect models|entities|effects|timelines|performances n
 * option shake|flash|particles|lod value
 * bench name n         average time of n frames
 * record name seconds  30 pictures a second, name-0000.png and so on
 * </pre>
 */
final class GameCheck {
    private final ArrayDeque<String> steps = new ArrayDeque<>();
    private final Path out = Path.of("screenshots");
    private int wait = 60;
    private long waitUntil = Long.MIN_VALUE;
    private boolean started;
    private double[] camera = {0, 0, 0, 0, 0};
    private CameraRenderState seen;
    private boolean busy;
    private int missed;
    private String record;
    private int recordLeft;
    private int recordCount;
    private long recordStart;
    private final StringBuilder recordTimes = new StringBuilder();
    private String bench;
    private int benchLeft;
    private int benchCount;
    private long benchStart;
    private long benchBytes;

    GameCheck(String script) {
        try {
            for (String line : Files.readAllLines(Path.of(script))) {
                if (!line.isBlank() && !line.startsWith("#")) {
                    steps.add(line.strip());
                }
            }
            Files.createDirectories(out);
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    void register() {
        NeoForge.EVENT_BUS.addListener(RenderFrameEvent.Post.class, e -> frame());
        NeoForge.EVENT_BUS.addListener(RenderLevelStageEvent.AfterLevel.class,
                e -> seen = e.getLevelRenderState().cameraRenderState);
        NeoForge.EVENT_BUS.addListener(ViewportEvent.ComputeFov.class, e -> e.setFOV(50));
    }

    private void frame() {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null || mc.level == null || mc.gui.overlay() != null || busy) {
            if (started && mc.level == null && mc.gui.screen() instanceof TitleScreen && !steps.isEmpty()
                    && steps.peek().startsWith("join ")) {
                String address = steps.poll().substring(5);
                ConnectScreen.startConnecting(new TitleScreen(), mc, ServerAddress.parseString(address),
                        new ServerData("check", address, ServerData.Type.OTHER), false, null);
                wait = 60;
            }
            return;
        }
        if (!started) {
            started = true;
            mc.gui.hud.toggle();
            mc.options.pauseOnLostFocus = false;
        }
        mc.player.snapTo(camera[0], camera[1] - mc.player.getEyeHeight(), camera[2], (float) camera[3], (float) camera[4]);
        mc.player.setDeltaMovement(0, 0, 0);
        if (recordLeft > 0) {
            if ((System.nanoTime() - recordStart) * 30 / 1_000_000_000L >= recordCount) {
                String file = String.format(java.util.Locale.ROOT, "%s-%04d.png", record, recordCount++);
                Screenshot.grab(mc.gameDirectory, file, mc.gameRenderer.mainRenderTarget(), 1, m -> { });
                recordTimes.append((System.nanoTime() - recordStart) / 1e9).append('\n');
                if (--recordLeft == 0) {
                    try {
                        Files.writeString(out.resolve(record + "-times.txt"), recordTimes);
                    } catch (IOException e) {
                        throw new java.io.UncheckedIOException(e);
                    }
                    ModelEngine.LOGGER.info("CHECK recorded {} pictures in {} s", recordCount,
                            (System.nanoTime() - recordStart) / 1e9);
                }
            }
            return;
        }
        if (benchLeft > 0) {
            if (--benchLeft == 0) {
                ModelEngine.LOGGER.info("CHECK bench {} {} ms per frame", bench,
                        (System.nanoTime() - benchStart) / 1e6 / benchCount);
                ModelEngine.LOGGER.info("CHECK profile {} {}, garbage {} KB per frame", bench, RenderStats.report(benchCount),
                        (allocated() - benchBytes) / 1024 / benchCount);
                RenderStats.enable(false);
            }
            return;
        }
        if (wait > 0 || System.nanoTime() < waitUntil) {
            wait = Math.max(0, wait - 1);
            return;
        }
        String step = steps.poll();
        if (step == null) {
            ModelEngine.LOGGER.info("CHECK finished");
            mc.stop();
            return;
        }
        try {
            run(mc, step);
        } catch (IOException | RuntimeException e) {
            ModelEngine.LOGGER.error("CHECK FAILED {}", step, e);
            mc.stop();
        }
    }

    private void run(Minecraft mc, String step) throws IOException {
        String[] a = step.split(" ");
        switch (a[0]) {
            case "camera" -> {
                for (int i = 0; i < 5; i++) {
                    camera[i] = Double.parseDouble(a[i + 1]);
                }
                wait = 3;
            }
            case "frames" -> wait = Integer.parseInt(a[1]);
            case "seconds" -> waitUntil = System.nanoTime() + (long) (Double.parseDouble(a[1]) * 1e9);
            case "shot" -> {
                // a server may put the player back for a moment; never photograph from the wrong place
                if (seen.pos.distanceToSqr(camera[0], camera[1], camera[2]) > 1e-4) {
                    if (++missed > 300) {
                        throw new IllegalStateException("the camera does not reach its place");
                    }
                    steps.addFirst(step);
                    return;
                }
                missed = 0;
                busy = true;
                writeCamera(a[1]);
                Screenshot.grab(mc.gameDirectory, a[1] + ".png", mc.gameRenderer.mainRenderTarget(), 1, m -> busy = false);
            }
            case "bench" -> {
                bench = a[1];
                benchLeft = benchCount = Integer.parseInt(a[2]);
                RenderStats.enable(true);
                benchBytes = allocated();
                benchStart = System.nanoTime();
            }
            case "record" -> {
                record = a[1];
                recordLeft = Math.round(Float.parseFloat(a[2]) * 30);
                recordCount = 0;
                recordTimes.setLength(0);
                recordStart = System.nanoTime();
            }
            case "leave" -> mc.disconnect(new TitleScreen(), false);
            case "packs" -> packs(mc, List.of(a).subList(1, a.length));
            case "option" -> (switch (a[1]) {
                case "shake" -> ClientConfig.CAMERA_SHAKE;
                case "flash" -> ClientConfig.FLASH;
                case "lod" -> ClientConfig.LEVEL_OF_DETAIL;
                default -> ClientConfig.PARTICLES;
            }).set(Double.parseDouble(a[2]));
            case "expect" -> expect(mc, a[1], Integer.parseInt(a[2]));
            default -> {
                if (!step.startsWith("/")) {
                    throw new IllegalArgumentException("unknown step");
                }
                var server = mc.getSingleplayerServer();
                if (server == null) {
                    mc.player.connection.sendCommand(step.substring(1));
                    wait = 2;
                    return;
                }
                server.execute(() -> server.getCommands().performPrefixedCommand(server.createCommandSourceStack(), step));
                wait = 2;
            }
        }
    }

    private void packs(Minecraft mc, List<String> names) {
        var repository = mc.getResourcePackRepository();
        repository.reload();
        for (String id : List.copyOf(repository.getSelectedIds())) {
            if (id.startsWith("file/")) {
                repository.removePack(id);
            }
        }
        for (String n : names) {
            if (!repository.addPack("file/" + n)) {
                throw new IllegalStateException("no pack " + n);
            }
        }
        busy = true;
        mc.reloadResourcePacks().whenComplete((r, e) -> mc.execute(() -> {
            busy = false;
            wait = 5;
        }));
    }

    private void expect(Minecraft mc, String what, int count) {
        int found = switch (what) {
            case "models" -> ModelRegistry.INSTANCE.ids().size();
            case "effects" -> EffectRegistry.INSTANCE.ids().size();
            case "timelines" -> TimelineRegistry.INSTANCE.ids().size();
            case "performances" -> Performances.count();
            case "entities" -> {
                int n = 0;
                for (Entity e : mc.level.entitiesForRendering()) {
                    n += e instanceof TestDisplay ? 1 : 0;
                }
                yield n;
            }
            default -> throw new IllegalArgumentException(what);
        };
        ModelEngine.LOGGER.info("CHECK {} {} (expected {}, found {})", found == count ? "ok" : "WRONG", what, count, found);
    }

    private void writeCamera(String name) throws IOException {
        JsonObject o = new JsonObject();
        o.add("position", list(seen.pos.x, seen.pos.y, seen.pos.z));
        float[] m = new float[16];
        o.add("projection", list(seen.projectionMatrix.get(m)));
        o.add("view", list(seen.viewRotationMatrix.get(m)));
        Files.writeString(out.resolve(name + ".json"), o.toString());
    }

    /** Bytes the render thread has asked for so far. */
    private static long allocated() {
        return ((com.sun.management.ThreadMXBean) java.lang.management.ManagementFactory.getThreadMXBean())
                .getCurrentThreadAllocatedBytes();
    }

    private static JsonArray list(float... v) {
        JsonArray a = new JsonArray();
        for (float f : v) {
            a.add(f);
        }
        return a;
    }

    private static JsonArray list(double... v) {
        JsonArray a = new JsonArray();
        for (double d : v) {
            a.add(d);
        }
        return a;
    }
}
