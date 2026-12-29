package io.github.kurumimnm.modelengine.engine.model;

/**
 * Cuboid sides. The corner table repeats model_factory/bake.py: corners at uv (0,0) (0,1) (1,1) (1,0),
 * counter-clockwise from outside, so the picture reads upright when you look at the side.
 */
public enum Face {
    NORTH(0, 0, -1, new int[] {1, 1, -1}, new int[] {1, -1, -1}, new int[] {-1, -1, -1}, new int[] {-1, 1, -1}),
    SOUTH(0, 0, 1, new int[] {-1, 1, 1}, new int[] {-1, -1, 1}, new int[] {1, -1, 1}, new int[] {1, 1, 1}),
    EAST(1, 0, 0, new int[] {1, 1, 1}, new int[] {1, -1, 1}, new int[] {1, -1, -1}, new int[] {1, 1, -1}),
    WEST(-1, 0, 0, new int[] {-1, 1, -1}, new int[] {-1, -1, -1}, new int[] {-1, -1, 1}, new int[] {-1, 1, 1}),
    UP(0, 1, 0, new int[] {-1, 1, -1}, new int[] {-1, 1, 1}, new int[] {1, 1, 1}, new int[] {1, 1, -1}),
    DOWN(0, -1, 0, new int[] {-1, -1, 1}, new int[] {-1, -1, -1}, new int[] {1, -1, -1}, new int[] {1, -1, 1});

    public final int nx;
    public final int ny;
    public final int nz;
    private final int[][] corners;

    Face(int nx, int ny, int nz, int[]... corners) {
        this.nx = nx;
        this.ny = ny;
        this.nz = nz;
        this.corners = corners;
    }

    /** Sign of the corner on an axis, -1 or 1. */
    public int corner(int index, int axis) {
        return corners[index][axis];
    }
}
