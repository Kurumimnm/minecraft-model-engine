package io.github.kurumimnm.modelengine.client.engine.render;

import io.github.kurumimnm.modelengine.engine.animation.Animator;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.util.function.Function;
import net.minecraft.resources.Identifier;

/** One visible object: its own pose on top of a shared model. Survives resource reloads. Render thread only. */
public final class ModelInstance {
    private Identifier id;
    private LoadedModel model;
    private Pose pose;
    private Animator animator;
    private Object controller;
    private int generation = -1;
    private int level;
    /** How far head and feet have got; see Natural. */
    final Natural natural = new Natural();

    public ModelInstance(Identifier id) {
        this.id = id;
    }

    public Identifier id() {
        return id;
    }

    public void setModel(Identifier id) {
        if (!id.equals(this.id)) {
            this.id = id;
            generation = -1;
        }
    }

    /** The current model. After a reload the pose starts again from rest and nothing is playing. */
    public LoadedModel model() {
        ModelRegistry registry = ModelRegistry.INSTANCE;
        if (generation != registry.generation()) {
            generation = registry.generation();
            model = registry.get(id);
            pose = new Pose(model.definition());
            animator = new Animator(model.definition(), model.clips());
            controller = null;
        }
        return model;
    }

    public Pose pose() {
        model();
        return pose;
    }

    public Animator animator() {
        model();
        return animator;
    }

    /**
     * Whatever drives this object, made on first use and again after a reload, because bone numbers may change.
     * Always pass the same kind of factory.
     */
    @SuppressWarnings("unchecked")
    public <C> C controller(Function<ModelInstance, C> factory) {
        model();
        if (controller == null) {
            controller = factory.apply(this);
        }
        return (C) controller;
    }

    /** At full detail. */
    public ModelRenderState extract() {
        return new ModelRenderState(model(), pose);
    }

    /** With the detail that suits a height on the screen. */
    public ModelRenderState extract(float pixels) {
        level = model().definition().level(pixels, level);
        return new ModelRenderState(model(), pose, model().atLevel(level));
    }

    /** With one fixed level of detail; 0 is the full model. */
    public ModelRenderState extractLevel(int level) {
        return new ModelRenderState(model(), pose, model().atLevel(level));
    }
}
