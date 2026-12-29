package io.github.kurumimnm.modelengine.client.engine.render;

import io.github.kurumimnm.modelengine.engine.model.Pose;
import net.minecraft.resources.Identifier;

/** One visible object: its own pose on top of a shared model. Survives resource reloads. Render thread only. */
public final class ModelInstance {
    private Identifier id;
    private LoadedModel model;
    private Pose pose;
    private int generation = -1;

    public ModelInstance(Identifier id) {
        this.id = id;
    }

    public void setModel(Identifier id) {
        if (!id.equals(this.id)) {
            this.id = id;
            generation = -1;
        }
    }

    /** The current model; after a reload the pose starts again from rest. */
    public LoadedModel model() {
        ModelRegistry registry = ModelRegistry.INSTANCE;
        if (generation != registry.generation()) {
            generation = registry.generation();
            model = registry.get(id);
            pose = new Pose(model.definition());
        }
        return model;
    }

    public Pose pose() {
        model();
        return pose;
    }

    public ModelRenderState extract() {
        return new ModelRenderState(model(), pose);
    }
}
