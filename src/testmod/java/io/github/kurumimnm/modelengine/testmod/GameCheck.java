package io.github.kurumimnm.modelengine.testmod;

import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.mojang.blaze3d.platform.InputConstants;
import com.mojang.blaze3d.systems.RenderSystem;
import com.mojang.renderpearl.api.device.DeviceInfo;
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
import net.minecraft.client.InactivityFpsLimit;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Options;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.components.AbstractWidget;
import net.minecraft.client.gui.components.events.GuiEventListener;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.TitleScreen;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.client.input.MouseButtonInfo;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;
import net.minecraft.client.renderer.state.level.CameraRenderState;
import net.minecraft.core.registries.Registries;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.level.GameType;
import net.minecraft.world.level.LevelSettings;
import net.minecraft.world.level.WorldDataConfiguration;
import net.minecraft.world.level.levelgen.WorldOptions;
import net.minecraft.world.level.levelgen.presets.WorldPresets;
import net.neoforged.fml.ModList;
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
 * packs [name ...]     enable exactly these folders of resourcepacks/, and reload; their data/ counts after /reload
 * leave                disconnect
 * join host:port
 * expect models|entities|effects|timelines|performances n
 * option shake|flash|particles|lod value
 * client command       as if typed into the chat
 * press text           click the button of the open screen with this text
 * drag x y dx dy n     with mouse button n, in GUI pixels
 * scroll x y n
 * close                Escape
 * bench name n         time of n frames, at most 15 seconds
 * distance chunks      render distance
 * limit fps            frame limit, 0 for none; vertical sync off
 * play                 hand the game over to the person and keep it open, in creative mode at the place of the camera
 * record name seconds  30 pictures a second, name-0000.png and so on
 * </pre>
 * The results also go to check-report.json. With the property {@code model_engine.check.world} the game opens this flat
 * world by itself and makes it first if it is missing.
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
    private boolean playing;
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
    private float[] benchTimes;
    private long benchLast;
    private final String world = System.getProperty("model_engine.check.world");
    private boolean opening;
    private final JsonObject report = new JsonObject();
    private final JsonArray benches = new JsonArray();
    private final JsonArray checks = new JsonArray();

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
        NeoForge.EVENT_BUS.addListener(ViewportEvent.ComputeFov.class, e -> {
            if (!playing) {
                e.setFOV(50);
            }
        });
    }

    private void frame() {
        if (playing) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null || mc.level == null || mc.gui.overlay() != null || busy) {
            if (world != null && !opening && !started && mc.level == null && mc.gui.overlay() == null && mc.gui.screen() != null) {
                opening = true;
                open(mc);
            }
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
            mc.options.inactivityFpsLimit().set(InactivityFpsLimit.MINIMIZED);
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
            long now = System.nanoTime();
            benchTimes[benchCount - benchLeft] = (now - benchLast) / 1e6f;
            benchLast = now;
            if (--benchLeft == 0 || now - benchStart > 15_000_000_000L) {      // slow computers need fewer frames
                benchCount -= benchLeft;
                benchLeft = 0;
                benchTimes = java.util.Arrays.copyOf(benchTimes, benchCount);
                double mean = (now - benchStart) / 1e6 / benchCount;
                String profile = RenderStats.report(benchCount);
                long garbage = (allocated() - benchBytes) / 1024 / benchCount;
                ModelEngine.LOGGER.info("CHECK bench {} {} ms per frame", bench, mean);
                ModelEngine.LOGGER.info("CHECK profile {} {}, garbage {} KB per frame", bench, profile, garbage);
                RenderStats.enable(false);
                java.util.Arrays.sort(benchTimes);
                JsonObject o = new JsonObject();
                o.addProperty("name", bench);
                o.addProperty("frames", benchCount);
                o.addProperty("limit", mc.options.framerateLimit().get());
                o.addProperty("fps", round(1000 / mean));
                o.addProperty("mean_ms", round(mean));
                o.addProperty("median_ms", round(benchTimes[benchCount / 2]));
                o.addProperty("slowest_1_percent_ms", round(benchTimes[(int) (benchCount * 0.99)]));
                o.addProperty("profile", profile);
                o.addProperty("garbage_kb_per_frame", garbage);
                benches.add(o);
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
            report(mc, "finished");
            mc.stop();
            return;
        }
        try {
            run(mc, step);
        } catch (IOException | RuntimeException e) {
            ModelEngine.LOGGER.error("CHECK FAILED {}", step, e);
            report(mc, "failed at '" + step + "': " + e);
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
                benchTimes = new float[benchCount];
                benchStart = benchLast = System.nanoTime();
            }
            case "distance" -> mc.options.renderDistance().set(Integer.parseInt(a[1]));
            case "limit" -> {
                int fps = Integer.parseInt(a[1]);
                mc.options.enableVsync().set(false);
                mc.options.framerateLimit().set(fps == 0 ? Options.UNLIMITED_FRAMERATE_CUTOFF : fps);
                wait = 5;
            }
            case "play" -> {
                mc.gui.hud.toggle();
                mc.options.inactivityFpsLimit().set(InactivityFpsLimit.AFK);
                mc.player.connection.sendCommand("gamemode creative");
                playing = true;
                ModelEngine.LOGGER.info("CHECK now playing");
            }
            case "record" -> {
                record = a[1];
                recordLeft = Math.round(Float.parseFloat(a[2]) * 30);
                recordCount = 0;
                recordTimes.setLength(0);
                recordStart = System.nanoTime();
            }
            case "client" -> {
                mc.player.connection.sendCommand(step.substring(7));
                wait = 3;
            }
            case "press" -> {
                AbstractWidget w = null;
                for (GuiEventListener c : mc.gui.screen().children()) {
                    if (c instanceof AbstractWidget x && x.active && x.getMessage().getString().contains(step.substring(6))) {
                        w = x;
                    }
                }
                if (w == null) {
                    throw new IllegalStateException("no such button");
                }
                MouseButtonEvent e = mouse(w.getX() + w.getWidth() / 2.0, w.getY() + w.getHeight() / 2.0, 1);
                mc.gui.screen().mouseClicked(e, false);
                mc.gui.screen().mouseReleased(e);
                wait = 2;
            }
            case "drag" -> {
                double x = Double.parseDouble(a[1]);
                double y = Double.parseDouble(a[2]);
                double dx = Double.parseDouble(a[3]);
                double dy = Double.parseDouble(a[4]);
                int button = Integer.parseInt(a[5]);
                mc.gui.screen().mouseClicked(mouse(x, y, button), false);
                mc.gui.screen().mouseDragged(mouse(x + dx, y + dy, button), dx, dy);
                mc.gui.screen().mouseReleased(mouse(x + dx, y + dy, button));
                wait = 2;
            }
            case "scroll" -> mc.gui.screen().mouseScrolled(Double.parseDouble(a[1]), Double.parseDouble(a[2]), 0, Double.parseDouble(a[3]));
            case "close" -> mc.gui.screen().keyPressed(new KeyEvent(InputConstants.KEY_ESCAPE, 0, 0));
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

    private static MouseButtonEvent mouse(double x, double y, int button) {
        return new MouseButtonEvent(x, y, new MouseButtonInfo(button, 0));
    }

    private void packs(Minecraft mc, List<String> names) {
        var repository = mc.getResourcePackRepository();
        repository.reload();
        for (String id : List.copyOf(repository.getSelectedIds())) {
            if (id.startsWith("file/")) {
                repository.removePack(id);
            }
        }
        TestMod.packs = names.stream().map(n -> "file/" + n).collect(java.util.stream.Collectors.toUnmodifiableSet());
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
        JsonObject o = new JsonObject();
        o.addProperty("what", what);
        o.addProperty("expected", count);
        o.addProperty("found", found);
        checks.add(o);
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

    private void open(Minecraft mc) {
        if (mc.getLevelSource().levelExists(world)) {
            mc.createWorldOpenFlows().openWorld(world, () -> mc.gui.setScreen(new TitleScreen()));
            return;
        }
        mc.createWorldOpenFlows().createFreshLevel(world,
                new LevelSettings(world, GameType.SPECTATOR, LevelSettings.DifficultySettings.DEFAULT, true, WorldDataConfiguration.DEFAULT),
                new WorldOptions(0, false, false),
                registries -> registries.lookupOrThrow(Registries.WORLD_PRESET).getOrThrow(WorldPresets.FLAT).value().createWorldDimensions(),
                new TitleScreen());
    }

    /** What ran where, so results of different computers can be told apart. */
    private void report(Minecraft mc, String end) {
        DeviceInfo g = RenderSystem.getDevice().getDeviceInfo();
        report.addProperty("end", end);
        report.addProperty("graphics", g.name());
        report.addProperty("type", g.type().name());
        report.addProperty("vendor", g.vendorName());
        report.addProperty("backend", g.backendName());
        report.addProperty("driver", g.driverInfo());
        report.addProperty("width", mc.getWindow().getWidth());
        report.addProperty("height", mc.getWindow().getHeight());
        report.addProperty("system", System.getProperty("os.name") + " " + System.getProperty("os.version") + " " + System.getProperty("os.arch"));
        report.addProperty("java", System.getProperty("java.version"));
        report.addProperty("render_distance", mc.options.renderDistance().get());
        JsonArray mods = new JsonArray();
        ModList.get().getMods().forEach(m -> mods.add(m.getModId() + " " + m.getVersion()));
        report.add("mods", mods);
        report.add("checks", checks);
        report.add("benches", benches);
        try {
            Files.writeString(Path.of("check-report.json"), new GsonBuilder().setPrettyPrinting().disableHtmlEscaping().create().toJson(report));
        } catch (IOException e) {
            ModelEngine.LOGGER.error("CHECK cannot write the report", e);
        }
    }

    private static double round(double v) {
        return Math.round(v * 1000) / 1000.0;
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
