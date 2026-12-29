package io.github.kurumimnm.modelengine.engine.vfx;

/** The part of the world that effects look at. For pictures only; the server decides what is really hit. */
public interface Surroundings {
    Surroundings EMPTY = new Surroundings() {
        @Override
        public double free(double x, double y, double z, double dx, double dy, double dz, double length) {
            return length;
        }

        @Override
        public void tops(double x0, double z0, double x1, double z1, double low, double high, Top out) {
        }
    };

    /** How far one gets from a point along a unit direction before a block is in the way, at most {@code length}. */
    double free(double x, double y, double z, double dx, double dy, double dz, double length);

    /** Reports the free tops of blocks within a box. */
    void tops(double x0, double z0, double x1, double z1, double low, double high, Top out);

    interface Top {
        void accept(double x0, double z0, double x1, double z1, double y);
    }
}
