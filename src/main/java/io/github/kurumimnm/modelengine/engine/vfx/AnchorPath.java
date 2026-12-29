package io.github.kurumimnm.modelengine.engine.vfx;

import java.util.ArrayList;
import java.util.List;
import org.joml.Quaternionf;
import org.jspecify.annotations.Nullable;

/** The recent way of an anchor. Between the samples it follows a smooth curve, so fast swings do not look angular. */
public final class AnchorPath {
    /** An effect rarely begins exactly on a frame; up to this many seconds the first sample stands in. */
    private static final double SLACK = 0.25;

    private final List<Double> times = new ArrayList<>();
    private final List<Anchor> anchors = new ArrayList<>();

    /** Times must not go back; the same time again replaces the sample. */
    public void add(double time, Anchor anchor, double memory) {
        int n = times.size();
        if (n > 0 && time <= times.get(n - 1)) {
            if (time == times.get(n - 1)) {
                anchors.set(n - 1, anchor);
            }
            return;
        }
        times.add(time);
        anchors.add(anchor);
        // one more on each side is needed for the curve
        int old = 0;
        while (old + 3 < times.size() && times.get(old + 2) < time - memory) {
            old++;
        }
        times.subList(0, old).clear();
        anchors.subList(0, old).clear();
    }

    public boolean isEmpty() {
        return times.isEmpty();
    }

    public Anchor last() {
        return anchors.getLast();
    }

    /** A box around the whole way with a margin per unit of scale: smallest x y z, largest x y z. */
    double[] box(double margin) {
        double inf = Double.POSITIVE_INFINITY;
        double[] b = {inf, inf, inf, -inf, -inf, -inf};
        for (Anchor a : anchors) {
            // the smooth curve can swing a little beyond the samples
            double m = margin * Math.abs(a.scale()) + 0.5;
            for (int k = 0; k < 3; k++) {
                b[k] = Math.min(b[k], axis(a, k) - m);
                b[k + 3] = Math.max(b[k + 3], axis(a, k) + m);
            }
        }
        return b;
    }

    double firstTime() {
        return times.getFirst();
    }

    /** Null for a time that nobody saw. */
    public @Nullable Anchor at(double t) {
        int n = times.size();
        if (n == 0 || t < times.getFirst() - SLACK) {
            return null;
        }
        if (t <= times.getFirst()) {
            return anchors.getFirst();
        }
        if (t >= times.get(n - 1)) {
            return anchors.get(n - 1);
        }
        int i = n - 2;
        while (times.get(i) > t) {
            i--;
        }
        Anchor a = anchors.get(i);
        Anchor b = anchors.get(i + 1);
        double h = times.get(i + 1) - times.get(i);
        double s = (t - times.get(i)) / h;
        double[] p = new double[3];
        for (int k = 0; k < 3; k++) {
            double pa = axis(a, k);
            double pb = axis(b, k);
            double slope = (pb - pa) / h;
            double ma = i > 0 ? (pb - axis(anchors.get(i - 1), k)) / (times.get(i + 1) - times.get(i - 1)) : slope;
            double mb = i + 2 < n ? (axis(anchors.get(i + 2), k) - pa) / (times.get(i + 2) - times.get(i)) : slope;
            double s2 = s * s;
            double s3 = s2 * s;
            p[k] = (2 * s3 - 3 * s2 + 1) * pa + (s3 - 2 * s2 + s) * h * ma + (3 * s2 - 2 * s3) * pb + (s3 - s2) * h * mb;
        }
        return new Anchor(p[0], p[1], p[2], a.rotation().slerp(b.rotation(), (float) s, new Quaternionf()),
                (float) (a.scale() + (b.scale() - a.scale()) * s));
    }

    private static double axis(Anchor a, int k) {
        return k == 0 ? a.x() : k == 1 ? a.y() : a.z();
    }
}
