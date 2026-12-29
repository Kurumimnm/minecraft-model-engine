package io.github.kurumimnm.modelengine.client.engine.vfx;

import net.neoforged.neoforge.common.ModConfigSpec;

/** What each player can turn down for themselves; {@code config/model_engine-client.toml}. */
public final class VfxConfig {
    public static final ModConfigSpec SPEC;
    public static final ModConfigSpec.DoubleValue CAMERA_SHAKE;
    public static final ModConfigSpec.DoubleValue FLASH;
    public static final ModConfigSpec.DoubleValue PARTICLES;

    static {
        ModConfigSpec.Builder b = new ModConfigSpec.Builder();
        CAMERA_SHAKE = b.comment("How much effects shake the camera. 0 turns it off.").defineInRange("cameraShake", 1.0, 0, 1);
        FLASH = b.comment("How strongly effects tint the whole screen. 0 turns it off.").defineInRange("flash", 1.0, 0, 1);
        PARTICLES = b.comment("How many of the particles of an effect are shown.").defineInRange("particles", 1.0, 0, 1);
        SPEC = b.build();
    }

    private VfxConfig() {
    }
}
