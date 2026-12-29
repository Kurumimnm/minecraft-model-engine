package io.github.kurumimnm.modelengine;

import com.mojang.logging.LogUtils;
import net.neoforged.fml.common.Mod;
import org.slf4j.Logger;

/** Entry point. Common code only: nothing here may touch client classes. */
@Mod(ModelEngine.MOD_ID)
public final class ModelEngine {
    public static final String MOD_ID = "model_engine";
    public static final Logger LOGGER = LogUtils.getLogger();

    public ModelEngine() {
        LOGGER.info("Model Engine loaded");
    }
}
