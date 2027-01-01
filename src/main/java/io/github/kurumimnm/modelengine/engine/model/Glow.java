package io.github.kurumimnm.modelengine.engine.model;

/** How strongly a texel shines. The glow picture holds the light itself: the colour times its strength. */
public final class Glow {
    private Glow() {
    }

    /**
     * The glowing layer is blended over the lit one, so a weak glow has to let it through; drawn solid, half a glow
     * would make a texel darker by day. Returns ARGB: the strength as alpha, and the colour at full strength.
     */
    public static int over(int base, int glow) {
        double strength = 0;
        for (int s = 0; s <= 16; s += 8) {
            int g = glow >> s & 255;
            if (g > 0) {
                strength = Math.max(strength, (double) g / Math.max(base >> s & 255, 1));
            }
        }
        int alpha = (int) Math.round(Math.min(strength, 1) * (glow >>> 24));
        if (alpha == 0 || strength >= 1) {
            return alpha << 24 | glow & 0xFFFFFF;
        }
        int out = alpha << 24;
        for (int s = 0; s <= 16; s += 8) {
            out |= Math.min((int) Math.round((glow >> s & 255) / strength), 255) << s;
        }
        return out;
    }
}
