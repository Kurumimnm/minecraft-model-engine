package io.github.kurumimnm.modelengine.engine.vfx;

/**
 * Time in ticks for everything visual, tied to the game time of the server. The server corrects the game time once
 * a second, which would show as jumps; this clock runs a little faster or slower instead, and never backwards.
 */
public final class EffectClock {
    private static final double SNAP = 40;
    private double now = Double.NaN;
    private double lastLocal;

    /**
     * @param server the game time as this side knows it
     * @param local ticks this side has really simulated; only differences count
     * @param running false while the world is frozen or paused
     */
    public double update(double server, double local, boolean running) {
        if (Double.isNaN(now) || Math.abs(server - now) > SNAP) {
            now = server;
        } else if (running) {
            double step = Math.max(0, local - lastLocal);
            now += step * (1 + Math.clamp((server - now - step) * 0.1, -0.9, 1.0));
        } else {
            // a stopped world has one moment, and everybody should see the same
            now += Math.max(0, server - now) * 0.1;
        }
        lastLocal = local;
        return now;
    }

    public double now() {
        return now;
    }

    public void reset() {
        now = Double.NaN;
    }
}
