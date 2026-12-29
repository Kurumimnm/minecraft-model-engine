package io.github.kurumimnm.modelengine.engine.model;

import java.util.List;
import java.util.Map;
import org.joml.Quaternionf;
import org.joml.Quaternionfc;
import org.joml.Vector3f;
import org.joml.Vector3fc;
import org.jspecify.annotations.Nullable;

/**
 * Immutable, shared description of a model: right-handed, Y-up, 1 unit = 1 block, facing -Z.
 * Bones are ordered so that parents come first; everything else refers to them by index.
 */
public record ModelDefinition(String id, int textureWidth, int textureHeight, List<Bone> bones, List<Cuboid> cuboids, List<Mesh> meshes,
                              List<Material> materials, List<Socket> sockets, Map<String, String> animationPaths,
                              List<Lod> lods) {

    /** A simpler version with the same bones, for use while the model is lower than {@code pixels} on the screen. */
    public record Lod(String path, float pixels) {
    }

    public ModelDefinition {
        bones = List.copyOf(bones);
        cuboids = List.copyOf(cuboids);
        meshes = List.copyOf(meshes);
        materials = List.copyOf(materials);
        sockets = List.copyOf(sockets);
        lods = List.copyOf(lods);
        animationPaths = Map.copyOf(animationPaths);
    }

    /** Local rest transform. {@code parent} is -1 for a root and always smaller than the bone's own index. */
    public record Bone(String name, int parent, Vector3fc translation, Quaternionfc rotation, Vector3fc scale) {
    }

    /** Box in the space of its bone. {@code uv[face]} is u0, v0, u1, v1 in 0..1, or null for a hidden side. */
    public record Cuboid(String name, int bone, int material, Vector3fc center, Vector3fc size, Quaternionfc rotation,
                         float @Nullable [][] uv) {
    }

    /**
     * A bending part. Positions and normals are in model space at the rest pose, uvs in 0..1, triangles
     * counter-clockwise from outside. Every vertex has {@code influences} entries in {@code joints} (bone numbers of
     * the model) and {@code weights}. The arrays are shared and must not be changed.
     */
    public record Mesh(String name, int material, int influences, float[] positions, float[] normals, float[] uvs,
                       int[] indices, int[] joints, float[] weights) {
        public int vertices() {
            return positions.length / 3;
        }
    }

    /** Texture paths are relative to the folder of the model. */
    public record Material(String name, String baseColor, @Nullable String emissive, AlphaMode alphaMode) {
    }

    public record Socket(String name, int bone, Vector3fc translation, Quaternionfc rotation) {
    }

    /** Index of a bone, or -1. */
    public int boneIndex(String name) {
        for (int i = 0; i < bones.size(); i++) {
            if (bones.get(i).name().equals(name)) {
                return i;
            }
        }
        return -1;
    }

    public @Nullable Socket socket(String name) {
        for (Socket s : sockets) {
            if (s.name().equals(name)) {
                return s;
            }
        }
        return null;
    }

    /**
     * Chooses the level of detail for a height on the screen; 0 is the full model. Going back to more detail needs a
     * little more, so a model at the border does not flicker between two versions.
     *
     * @param last the level in use until now
     */
    public int level(float pixels, int last) {
        int level = 0;
        for (int i = 0; i < lods.size(); i++) {
            if (pixels < lods.get(i).pixels() * (i < last ? 1.1f : 1)) {
                level = i + 1;
            }
        }
        return level;
    }

    /** One-block magenta cube shown in place of a model that is missing or broken. */
    public static ModelDefinition placeholder(String id) {
        float[][] uv = new float[6][];
        for (int i = 0; i < 6; i++) {
            uv[i] = new float[] {0, 0, 1, 1};
        }
        return new ModelDefinition(id, 16, 16,
                List.of(new Bone("root", -1, new Vector3f(), new Quaternionf(), new Vector3f(1))),
                List.of(new Cuboid("missing", 0, 0, new Vector3f(0, 0.5f, 0), new Vector3f(1), new Quaternionf(), uv)), List.of(),
                List.of(new Material("missing", "missing", null, AlphaMode.OPAQUE)), List.of(), Map.of(), List.of());
    }
}
