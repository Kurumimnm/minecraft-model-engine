package io.github.kurumimnm.modelengine.client.engine.viewer;

import com.mojang.blaze3d.platform.InputConstants;
import com.mojang.blaze3d.platform.NativeImage;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.client.engine.render.LoadedModel;
import io.github.kurumimnm.modelengine.client.engine.render.ModelInstance;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRegistry;
import io.github.kurumimnm.modelengine.client.engine.render.ModelRenderState;
import io.github.kurumimnm.modelengine.engine.animation.AnimationClip;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.TreeSet;
import java.util.concurrent.CompletableFuture;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.components.AbstractSliderButton;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.components.CycleButton;
import net.minecraft.client.gui.components.Tooltip;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.commands.Commands;
import net.minecraft.commands.SharedSuggestionProvider;
import net.minecraft.commands.arguments.IdentifierArgument;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import net.minecraft.util.Util;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.neoforge.client.event.RegisterClientCommandsEvent;
import net.neoforged.neoforge.client.event.RegisterPictureInPictureRenderersEvent;
import net.neoforged.neoforge.client.event.RenderFrameEvent;
import org.joml.Matrix4f;
import org.joml.Vector3f;
import org.jspecify.annotations.Nullable;

/**
 * Looks at one model from all sides: {@code /modelviewer [id]}. Shows what the game draws, not a separate preview,
 * and follows resource reloads. Pictures and GIFs contain only the model area and are taken from the rendered frame.
 */
public final class ViewerScreen extends Screen {
    private static final int PANEL = 148;
    private static final int BAR = 24;
    private static final int ROW = 18;
    private static final int GIF_DELAY = 4;
    private static final int GIF_SIDE = 640;
    private static final int GIF_FRAMES = 500;
    private static final float PITCH = 20;
    private static final float YAW = 30;
    private static final int[] BACKGROUNDS = {0xff30343c, 0xffc8ccd4, 0xff000000, 0xff00b140};
    private static final int[] AXES = {0xffff5050, 0xff50e050, 0xff6090ff};
    private static final List<Double> SPEEDS = List.of(1.0, 2.0, 0.1, 0.25, 0.5);

    private final ModelInstance instance;
    private Identifier id;
    private int generation = -1;
    private String clip = "";
    private boolean playing = true;
    private double time;
    private double speed = 1;
    private long lastFrame = System.nanoTime();
    private float yaw = YAW;
    private float pitch = PITCH;
    private float zoom = 1;
    private float panX;
    private float panY;
    private boolean turning;
    private boolean dragging;
    private boolean bones;
    private boolean sockets;
    private boolean bounds;
    private boolean floor = true;
    private boolean glow = true;
    private boolean bright = true;
    private int level;
    private int background;
    private final Vector3f center = new Vector3f();
    private float radius = 1;
    private @Nullable TimeSlider slider;
    private @Nullable Button play;
    private Component status = Component.empty();
    private @Nullable Recording recording;
    private boolean pictureWanted;

    private ViewerScreen(Identifier id) {
        super(Component.translatable("model_engine.viewer.title"));
        this.id = id;
        instance = new ModelInstance(id);
    }

    public static void register(IEventBus modBus, IEventBus gameBus) {
        modBus.addListener(RegisterPictureInPictureRenderersEvent.class,
                e -> e.register(ViewerPicture.State.class, ViewerPicture::new));
        gameBus.addListener(RegisterClientCommandsEvent.class, e -> e.getDispatcher().register(Commands.literal("modelviewer")
                .executes(c -> open(null))
                .then(Commands.argument("model", IdentifierArgument.id())
                        .suggests((c, b) -> SharedSuggestionProvider.suggestResource(shown(), b))
                        .executes(c -> open(IdentifierArgument.getId(c, "model"))))));
        gameBus.addListener(RenderFrameEvent.Post.class, e -> {
            if (Minecraft.getInstance().gui.screen() instanceof ViewerScreen v) {
                v.rendered();
            }
        });
    }

    private static int open(@Nullable Identifier wanted) {
        List<Identifier> ids = shown();
        Identifier id = wanted != null || ids.isEmpty() ? wanted : ids.getFirst();
        if (id == null || !ModelRegistry.INSTANCE.ids().contains(id)) {
            Minecraft.getInstance().gui.hud.getChat().addClientSystemMessage(
                    Component.translatable("model_engine.viewer.unknown", String.valueOf(id)));
            return 0;
        }
        // the chat closes itself after the command, so the screen has to wait for that
        Minecraft.getInstance().schedule(() -> Minecraft.getInstance().gui.setScreen(new ViewerScreen(id)));
        return 1;
    }

    /** All models except the simpler versions of others. */
    private static List<Identifier> shown() {
        ModelRegistry r = ModelRegistry.INSTANCE;
        TreeSet<Identifier> out = new TreeSet<>(r.ids());
        for (Identifier i : r.ids()) {
            r.get(i).definition().lods().forEach(l -> out.remove(i.withSuffix("/" + l.path())));
        }
        return List.copyOf(out);
    }

    // ---- controls

    @Override
    protected void init() {
        LoadedModel model = instance.model();
        if (generation != ModelRegistry.INSTANCE.generation()) {
            generation = ModelRegistry.INSTANCE.generation();
            measure(model);
        }
        if (!model.clips().containsKey(clip)) {
            clip = "";
        }
        level = Math.min(level, model.levels() - 1);
        int[] at = {4, 4};

        List<Identifier> ids = new ArrayList<>(shown());
        if (!ids.contains(id)) {
            ids.add(id);
        }
        wide(at, CycleButton.<Identifier>builder(i -> Component.literal(i.toString()), id).withValues(ids).displayOnlyValue()
                .withTooltip(i -> Tooltip.create(Component.literal(i.toString())))
                .create(0, 0, 10, 10, text("model"), (b, v) -> choose(v)));
        List<String> clips = new ArrayList<>(List.of(""));
        clips.addAll(new TreeSet<>(model.clips().keySet()));
        wide(at, CycleButton.<String>builder(c -> c.isEmpty() ? text("rest") : Component.literal(c), clip).withValues(clips)
                .create(0, 0, 10, 10, text("clip"), (b, v) -> {
                    clip = v;
                    time = 0;
                    rebuildWidgets();
                }));
        toggle(at, "bones", bones, v -> bones = v);
        toggle(at, "sockets", sockets, v -> sockets = v);
        toggle(at, "bounds", bounds, v -> bounds = v);
        toggle(at, "floor", floor, v -> floor = v);
        toggle(at, "glow", glow, v -> glow = v);
        toggle(at, "bright", bright, v -> bright = v);
        toggle(at, "turn", turning, v -> turning = v);
        half(at, Button.builder(text("background"), b -> background = (background + 1) % BACKGROUNDS.length).build());
        List<Integer> levels = new ArrayList<>();
        for (int i = 0; i < model.levels(); i++) {
            levels.add(i);
        }
        CycleButton<Integer> lod = half(at, CycleButton.<Integer>builder(i -> Component.literal(i.toString()), level).withValues(levels)
                .create(0, 0, 10, 10, text("level"), (b, v) -> level = v));
        lod.active = levels.size() > 1;
        half(at, Button.builder(text("reset"), b -> {
            yaw = YAW;
            pitch = PITCH;
            zoom = 1;
            panX = panY = 0;
        }).build());
        half(at, Button.builder(text("picture"), b -> pictureWanted = true).build());
        half(at, Button.builder(text("gif_turn"), b -> record(true)).tooltip(Tooltip.create(text("gif_turn.tip"))).build());
        Button once = half(at, Button.builder(text("gif_clip"), b -> record(false)).tooltip(Tooltip.create(text("gif_clip.tip"))).build());
        once.active = !clip.isEmpty();

        int y = height - BAR + 3;
        play = addRenderableWidget(Button.builder(Component.empty(), b -> {
            playing = !playing;
            showPlaying();
        }).bounds(PANEL + 4, y, 20, 18).build());
        showPlaying();
        addRenderableWidget(Button.builder(Component.literal("<"), b -> step(-1)).bounds(PANEL + 26, y, 16, 18).build());
        addRenderableWidget(Button.builder(Component.literal(">"), b -> step(1)).bounds(PANEL + 44, y, 16, 18).build());
        addRenderableWidget(CycleButton.<Double>builder(s -> Component.literal("x" + s), speed).withValues(SPEEDS).displayOnlyValue()
                .create(PANEL + 62, y, 36, 18, text("speed"), (b, v) -> speed = v));
        slider = addRenderableWidget(new TimeSlider(PANEL + 100, y, width - PANEL - 104, 18));
        slider.active = !clip.isEmpty();
    }

    private static Component text(String key) {
        return Component.translatable("model_engine.viewer." + key);
    }

    private void wide(int[] at, net.minecraft.client.gui.components.AbstractWidget w) {
        w.setRectangle(PANEL - 8, ROW - 2, at[0], at[1]);
        at[1] += ROW;
        addRenderableWidget(w);
    }

    private <W extends net.minecraft.client.gui.components.AbstractWidget> W half(int[] at, W w) {
        int size = (PANEL - 10) / 2;
        w.setRectangle(size, ROW - 2, at[0], at[1]);
        if (at[0] > 4) {
            at[0] = 4;
            at[1] += ROW;
        } else {
            at[0] += size + 2;
        }
        return addRenderableWidget(w);
    }

    private void toggle(int[] at, String key, boolean value, java.util.function.Consumer<Boolean> change) {
        half(at, CycleButton.onOffBuilder(value).create(0, 0, 10, 10, text(key), (b, v) -> change.accept(v)));
    }

    private void showPlaying() {
        if (play != null) {
            play.setMessage(Component.literal(playing ? "||" : "\u25b6"));
        }
    }

    private void step(int frames) {
        playing = false;
        showPlaying();
        AnimationClip c = current();
        if (c != null) {
            time = Math.clamp(local(c) + frames / 20.0, 0, c.duration());
        }
    }

    private void choose(Identifier model) {
        id = model;
        instance.setModel(model);
        level = 0;
        time = 0;
        measure(instance.model());
        rebuildWidgets();
    }

    /** A ball around the model in all its motions, so nothing leaves the picture while turning or playing. */
    private void measure(LoadedModel model) {
        Pose pose = new Pose(model.definition());
        Matrix4f none = new Matrix4f();
        float[] b = model.geometry().bounds(pose.snapshot(), none);
        for (AnimationClip c : model.clips().values()) {
            for (int i = 0; i <= 16; i++) {
                pose.reset();
                c.sample(c.duration() * i / 16.001, pose);
                pose.update();
                float[] n = model.geometry().bounds(pose.snapshot(), none);
                for (int a = 0; a < 3; a++) {
                    b[a] = Math.min(b[a], n[a]);
                    b[a + 3] = Math.max(b[a + 3], n[a + 3]);
                }
            }
        }
        if (b[0] > b[3]) {
            b = new float[] {0, 0, 0, 1, 1, 1};
        }
        center.set(b[0] + b[3], b[1] + b[4], b[2] + b[5]).mul(0.5f);
        radius = Math.max(0.05f, new Vector3f(b[3] - b[0], b[4] - b[1], b[5] - b[2]).length() / 2);
    }

    private @Nullable AnimationClip current() {
        return instance.model().clips().get(clip);
    }

    /** Clips that do not loop rest for a moment at the end before the viewer starts them again. */
    private double local(AnimationClip c) {
        return c.loop() ? c.local(time) : Math.min(c.duration(), Mth.positiveModulo(time, c.duration() + 0.5));
    }

    private boolean inView(double x, double y) {
        return x >= PANEL && y < height - BAR;
    }

    @Override
    public boolean mouseClicked(MouseButtonEvent event, boolean doubleClick) {
        if (recording != null) {
            return true;
        }
        dragging = inView(event.x(), event.y());
        return dragging || super.mouseClicked(event, doubleClick);
    }

    @Override
    public boolean mouseReleased(MouseButtonEvent event) {
        dragging = false;
        return super.mouseReleased(event);
    }

    @Override
    public boolean mouseDragged(MouseButtonEvent event, double dx, double dy) {
        if (!dragging) {
            return super.mouseDragged(event, dx, dy);
        }
        if (event.button() == InputConstants.MOUSE_BUTTON_LEFT) {
            yaw = Mth.wrapDegrees(yaw + (float) dx);
            pitch = Math.clamp(pitch + (float) dy, -90, 90);
        } else {
            panX += (float) dx / scale();
            panY += (float) dy / scale();
        }
        return true;
    }

    @Override
    public boolean mouseScrolled(double x, double y, double scrollX, double scrollY) {
        if (recording == null && inView(x, y)) {
            zoom = Math.clamp(zoom * (float) Math.pow(1.15, scrollY), 0.1f, 50);
            return true;
        }
        return super.mouseScrolled(x, y, scrollX, scrollY);
    }

    @Override
    public boolean keyPressed(KeyEvent event) {
        if (recording != null) {
            if (event.key() == InputConstants.KEY_ESCAPE) {
                recording.cancel();
            }
            return true;
        }
        return super.keyPressed(event);
    }

    @Override
    public void removed() {
        if (recording != null) {
            recording.cancel();
        }
    }

    // ---- picture

    private float scale() {
        return 0.48f * Math.min(width - PANEL, height - BAR) / radius * zoom;
    }

    /** Model space to blocks around the middle of the picture, x right, y down. */
    private Matrix4f view(float yaw) {
        return new Matrix4f().translation(panX, panY, 0).rotateZ(Mth.PI).rotateX((float) Math.toRadians(-pitch))
                .rotateY((float) Math.toRadians(yaw)).translate(-center.x, -center.y, -center.z);
    }

    @Override
    public void extractBackground(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float a) {
        graphics.fill(0, 0, width, height, 0xff1c1f24);
        graphics.fill(PANEL, 0, width, height - BAR, BACKGROUNDS[background]);
    }

    @Override
    public void extractRenderState(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float a) {
        LoadedModel model = instance.model();
        if (generation != ModelRegistry.INSTANCE.generation()) {
            rebuildWidgets();
            model = instance.model();
        }
        long now = System.nanoTime();
        double passed = Math.min(0.25, (now - lastFrame) / 1e9);
        lastFrame = now;
        AnimationClip c = current();
        float shownYaw = yaw;
        double shownTime;
        if (recording != null) {
            shownYaw = yaw + recording.yaw();
            shownTime = c == null ? 0 : c.loop() ? c.local(recording.time()) : Math.min(c.duration(), recording.time());
        } else {
            if (playing) {
                time += passed * speed;
            }
            if (turning && !dragging) {
                yaw = Mth.wrapDegrees(yaw + (float) passed * 45);
                shownYaw = yaw;
            }
            shownTime = c == null ? 0 : local(c);
        }
        Pose pose = instance.pose();
        pose.reset();
        if (c != null) {
            // the exact end of a loop is its start; while scrubbing the end should be the last key
            c.sample(c.loop() && !playing && time == c.duration() ? Math.nextDown(c.duration()) : shownTime, pose);
        }
        pose.update();
        if (slider != null) {
            slider.show(c, (float) shownTime);
        }

        Matrix4f view = view(shownYaw);
        float s = scale();
        graphics.enableScissor(PANEL, 0, width, height - BAR);
        if (floor) {
            floor(graphics, view, s);
        }
        graphics.disableScissor();
        ModelRenderState state = instance.extractLevel(level);
        state.glow = glow;
        state.exposure = bright ? 1 : 0.25f;
        graphics.submitPictureInPictureRenderState(new ViewerPicture.State(state, view, PANEL, 0, width, height - BAR, s));
        graphics.nextStratum();
        graphics.enableScissor(PANEL, 0, width, height - BAR);
        overlay(graphics, model, pose, view, s, mouseX, mouseY);
        graphics.disableScissor();
        super.extractRenderState(graphics, mouseX, mouseY, a);
        describe(graphics, model.atLevel(level), c);
    }

    private void describe(GuiGraphicsExtractor graphics, LoadedModel m, @Nullable AnimationClip c) {
        int y = 4 + ROW * 9;
        ModelDefinition d = m.definition();
        int triangles = m.geometry().quadCount() * 2;
        for (ModelDefinition.Mesh mesh : d.meshes()) {
            triangles += mesh.indices().length / 3;
        }
        List<Component> lines = new ArrayList<>();
        lines.add(Component.translatable("model_engine.viewer.info.shape", d.cuboids().size(), triangles));
        lines.add(Component.translatable("model_engine.viewer.info.rig", d.bones().size(), d.sockets().size()));
        lines.add(Component.translatable("model_engine.viewer.info.texture", d.textureWidth(), d.textureHeight()));
        if (m.isPlaceholder()) {
            lines.add(text("info.broken").copy().withColor(0xffff6060));
        }
        for (Component line : lines) {
            graphics.text(font, line, 5, y, 0xffb0b8c4, false);
            y += 9;
        }
        Component state = recording == null ? status
                : Component.translatable("model_engine.viewer.recording", recording.taken, recording.frames);
        for (var line : font.split(state, PANEL - 8)) {
            graphics.text(font, line, 5, y + 2, 0xffffe070, false);
            y += 9;
        }
    }

    private Vector3f place(Matrix4f view, float s, float x, float y, float z) {
        Vector3f p = view.transformPosition(new Vector3f(x, y, z));
        return p.set((PANEL + width) / 2f + p.x * s, (height - BAR) / 2f + p.y * s, p.z);
    }

    private static void line(GuiGraphicsExtractor g, Vector3f a, Vector3f b, int color) {
        float length = Vector3f.distance(a.x, a.y, 0, b.x, b.y, 0);
        if (length < 0.5f) {
            return;
        }
        g.pose().pushMatrix();
        g.pose().translate(a.x, a.y).rotate((float) Math.atan2(b.y - a.y, b.x - a.x)).scale(length / 16, 0.5f).translate(0, -0.5f);
        g.fill(0, 0, 16, 1, color);
        g.pose().popMatrix();
    }

    private static void dot(GuiGraphicsExtractor g, Vector3f p, int color) {
        g.pose().pushMatrix();
        g.pose().translate(p.x, p.y);
        g.fill(-1, -1, 1, 1, color);
        g.pose().popMatrix();
    }

    /** One square is one block; the arrow shows where the model looks. */
    private void floor(GuiGraphicsExtractor g, Matrix4f view, float s) {
        int r = Math.min(16, Mth.ceil(radius));
        int color = background == 1 ? 0x60303030 : 0x50ffffff;
        for (int i = -r; i <= r; i++) {
            line(g, place(view, s, i, 0, -r), place(view, s, i, 0, r), color);
            line(g, place(view, s, -r, 0, i), place(view, s, r, 0, i), color);
        }
        Vector3f tip = place(view, s, 0, 0, -r - 0.6f);
        line(g, place(view, s, 0, 0, -r), tip, 0xffffc040);
        line(g, place(view, s, -0.2f, 0, -r - 0.35f), tip, 0xffffc040);
        line(g, place(view, s, 0.2f, 0, -r - 0.35f), tip, 0xffffc040);
    }

    private void overlay(GuiGraphicsExtractor g, LoadedModel model, Pose pose, Matrix4f view, float s, int mouseX, int mouseY) {
        ModelDefinition d = model.definition();
        if (bounds) {
            float[] b = model.geometry().bounds(pose.snapshot(), new Matrix4f());
            for (int k = 0; k < 8; k++) {
                for (int a = 0; a < 3; a++) {
                    if ((k >> a & 1) == 0) {
                        int o = k | 1 << a;
                        line(g, place(view, s, b[(k & 1) * 3], b[1 + (k >> 1 & 1) * 3], b[2 + (k >> 2) * 3]),
                                place(view, s, b[(o & 1) * 3], b[1 + (o >> 1 & 1) * 3], b[2 + (o >> 2) * 3]), 0xffffffff);
                    }
                }
            }
            String size = String.format(Locale.ROOT, "%.2f x %.2f x %.2f", b[3] - b[0], b[4] - b[1], b[5] - b[2]);
            g.text(font, size, PANEL + 4, 4, 0xffffffff, true);
        }
        if (bones) {
            Vector3f[] at = new Vector3f[d.bones().size()];
            int near = -1;
            double best = 100;
            for (int i = 0; i < at.length; i++) {
                Vector3f p = pose.matrix(i).getTranslation(new Vector3f());
                at[i] = place(view, s, p.x, p.y, p.z);
                double distance = Mth.square(at[i].x - mouseX) + Mth.square(at[i].y - mouseY);
                if (distance < best) {
                    best = distance;
                    near = i;
                }
            }
            for (int i = 0; i < at.length; i++) {
                int parent = d.bones().get(i).parent();
                if (parent >= 0) {
                    line(g, at[parent], at[i], 0xffffd040);
                }
            }
            for (Vector3f p : at) {
                dot(g, p, 0xffff7020);
            }
            if (near >= 0 && recording == null) {
                g.text(font, d.bones().get(near).name(), (int) at[near].x + 5, (int) at[near].y - 4, 0xffffd040, true);
            }
        }
        if (sockets) {
            float length = radius * 0.15f;
            for (ModelDefinition.Socket k : d.sockets()) {
                Matrix4f m = pose.socket(k, new Matrix4f()).normalize3x3();
                Vector3f o = m.getTranslation(new Vector3f());
                Vector3f from = place(view, s, o.x, o.y, o.z);
                for (int a = 0; a < 3; a++) {
                    Vector3f e = m.transformPosition(new Vector3f().setComponent(a, length));
                    line(g, from, place(view, s, e.x, e.y, e.z), AXES[a]);
                }
                g.text(font, k.name(), (int) from.x + 4, (int) from.y + 2, 0xffa0f0ff, true);
            }
        }
    }

    /** The time inside the clip; marks show its events. */
    private final class TimeSlider extends AbstractSliderButton {
        private @Nullable AnimationClip shown;

        TimeSlider(int x, int y, int width, int height) {
            super(x, y, width, height, Component.empty(), 0);
        }

        void show(@Nullable AnimationClip clip, float now) {
            shown = clip;
            if (!dragging) {
                value = clip == null ? 0 : Math.clamp(now / clip.duration(), 0, 1);
            }
            setMessage(clip == null ? text("rest") : Component.literal(
                    String.format(Locale.ROOT, "%.2f / %.2f s", now, clip.duration())));
        }

        @Override
        protected void updateMessage() {
        }

        @Override
        protected void applyValue() {
            playing = false;
            showPlaying();
            if (shown != null) {
                time = value * shown.duration();
            }
        }

        @Override
        public void extractWidgetRenderState(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float a) {
            super.extractWidgetRenderState(graphics, mouseX, mouseY, a);
            if (shown == null) {
                return;
            }
            for (AnimationClip.Event e : shown.events()) {
                int x = getX() + 4 + Math.round(e.time() / shown.duration() * (getWidth() - 8));
                graphics.fill(x, getY() + 1, x + 1, getY() + getHeight() - 1, 0xffffc040);
                if (Math.abs(mouseX - x) < 3 && isMouseOver(mouseX, mouseY)) {
                    graphics.setTooltipForNextFrame(font, Component.literal(e.name()), mouseX, mouseY);
                }
            }
        }
    }

    // ---- pictures and GIFs

    /** A GIF in the making. Its time comes from the picture number, so a slow computer gives the same result. */
    private final class Recording {
        final boolean turn;
        final int frames;
        final double seconds;
        final Path file;
        int taken;
        boolean waiting;
        volatile boolean cancelled;
        private @Nullable GifWriter writer;
        private CompletableFuture<Void> work = CompletableFuture.completedFuture(null);

        Recording(boolean turn, double seconds, Path file) {
            this.turn = turn;
            this.seconds = Math.min(seconds, GIF_FRAMES * GIF_DELAY / 100.0);
            this.file = file;
            frames = Math.clamp(Math.round(this.seconds * 100 / GIF_DELAY), 2, GIF_FRAMES);
        }

        float yaw() {
            return turn ? 360f * taken / frames : 0;
        }

        double time() {
            AnimationClip c = current();
            // a clip that does not loop would jump during the turn, so it stands still at the chosen moment
            return turn && (c == null || !c.loop()) ? c == null ? 0 : start : seconds * taken / frames;
        }

        private final double start = current() == null ? 0 : local(current());

        void add(int[] rgb, int w, int h) {
            taken++;
            boolean last = taken == frames;
            work = work.thenRunAsync(() -> {
                try {
                    if (writer == null) {
                        writer = new GifWriter(file, w, h, GIF_DELAY);
                    }
                    writer.frame(rgb);
                    if (last) {
                        writer.close();
                    }
                } catch (IOException e) {
                    throw new java.io.UncheckedIOException(e);
                }
            }, Util.ioPool());
            if (last) {
                finish(null);
            }
        }

        void cancel() {
            cancelled = true;
            finish(text("cancelled"));
        }

        private void finish(@Nullable Component failure) {
            recording = null;
            status = failure != null ? failure : text("saving");
            work.whenCompleteAsync((r, e) -> {
                if (failure != null || e != null) {
                    try {
                        if (writer != null) {
                            writer.close();
                        }
                        Files.deleteIfExists(file);
                    } catch (IOException x) {
                        ModelEngine.LOGGER.warn("Cannot remove {}", file, x);
                    }
                }
                report(file, failure, e);
            }, Util.ioPool());
        }
    }

    private void report(Path file, @Nullable Component failure, @Nullable Throwable error) {
        if (error != null) {
            ModelEngine.LOGGER.error("Cannot write {}", file, error);
        } else if (failure == null) {
            ModelEngine.LOGGER.info("Saved {}", file);
        }
        Minecraft.getInstance().execute(() -> status = error != null ? text("failed")
                : failure != null ? failure : Component.translatable("model_engine.viewer.saved", file.getFileName().toString()));
    }

    private @Nullable Path file(String ending) {
        Path folder = Minecraft.getInstance().gameDirectory.toPath().resolve("screenshots").resolve("modelviewer");
        try {
            Files.createDirectories(folder);
        } catch (IOException e) {
            report(folder, null, e);
            return null;
        }
        String name = (id.getNamespace() + "-" + id.getPath() + (clip.isEmpty() ? "" : "-" + clip)).replaceAll("[^A-Za-z0-9._-]", "_");
        return folder.resolve(name + "-" + Util.getFilenameFormattedDateTime() + ending);
    }

    private void record(boolean turn) {
        AnimationClip c = current();
        double seconds;
        if (!turn) {
            if (c == null) {
                return;
            }
            seconds = c.loop() ? c.duration() : c.duration() + 0.5;
        } else {
            // whole rounds of a looping clip, so that the GIF closes without a jump
            seconds = c != null && c.loop() ? Math.max(1, Math.round(4 / c.duration())) * c.duration() : 4;
        }
        Path file = file(".gif");
        if (file != null) {
            recording = new Recording(turn, seconds, file);
        }
    }

    /** After a frame is on the screen: photograph it if somebody waits for it. */
    private void rendered() {
        Recording r = recording;
        if (r != null && !r.waiting) {
            r.waiting = true;
            Screenshot.takeScreenshot(minecraft.gameRenderer.mainRenderTarget(), image -> {
                try (image) {
                    int[] box = area(image);
                    int step = Mth.positiveCeilDiv(Math.max(box[2], box[3]), GIF_SIDE);
                    int[] rgb = shrink(image, box, step);
                    minecraft.execute(() -> {
                        r.waiting = false;
                        if (!r.cancelled) {
                            r.add(rgb, box[2] / step, box[3] / step);
                        }
                    });
                }
            });
        } else if (pictureWanted) {
            pictureWanted = false;
            Path file = file(".png");
            if (file == null) {
                return;
            }
            Screenshot.takeScreenshot(minecraft.gameRenderer.mainRenderTarget(), image -> {
                int[] box = area(image);
                NativeImage cut = new NativeImage(box[2], box[3], false);
                try (image) {
                    image.copyRect(cut, box[0], box[1], 0, 0, box[2], box[3], false, false);
                }
                Util.ioPool().execute(() -> {
                    IOException error = null;
                    try (cut) {
                        cut.writeToFile(file);
                    } catch (IOException e) {
                        error = e;
                    }
                    report(file, null, error);
                });
            });
        }
    }

    /** x, y, width and height of the model area in real pixels. */
    private int[] area(NativeImage image) {
        int scale = minecraft.getWindow().getGuiScale();
        int x = PANEL * scale;
        return new int[] {x, 0, image.getWidth() - x, Math.min(image.getHeight(), (height - BAR) * scale)};
    }

    private static int[] shrink(NativeImage image, int[] box, int step) {
        int w = box[2] / step;
        int h = box[3] / step;
        int[] out = new int[w * h];
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                int r = 0;
                int g = 0;
                int b = 0;
                for (int k = 0; k < step * step; k++) {
                    int p = image.getPixel(box[0] + x * step + k % step, box[1] + y * step + k / step);
                    r += p >> 16 & 255;
                    g += p >> 8 & 255;
                    b += p & 255;
                }
                int n = step * step;
                out[y * w + x] = r / n << 16 | g / n << 8 | b / n;
            }
        }
        return out;
    }
}
