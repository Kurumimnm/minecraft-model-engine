package io.github.kurumimnm.modelengine.testmod;

import io.github.kurumimnm.modelengine.engine.mob.ModelMobs;
import net.minecraft.core.registries.Registries;
import net.minecraft.server.packs.PackType;
import net.minecraft.server.packs.repository.FolderRepositorySource;
import net.minecraft.server.packs.repository.PackSource;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.MobCategory;
import net.minecraft.world.level.validation.DirectoryValidator;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.common.Mod;
import net.neoforged.fml.loading.FMLPaths;
import net.neoforged.neoforge.event.AddPackFindersEvent;
import net.neoforged.neoforge.registries.DeferredHolder;
import net.neoforged.neoforge.registries.DeferredRegister;

import java.util.Set;

@Mod(TestMod.MOD_ID)
public final class TestMod {
    public static final String MOD_ID = "model_engine_test";
    private static final DeferredRegister.Entities ENTITIES = DeferredRegister.createEntities(MOD_ID);
    public static final DeferredHolder<EntityType<?>, EntityType<TestDisplay>> DISPLAY = ENTITIES.registerEntityType(
            "display", TestDisplay::new, MobCategory.MISC, b -> b.sized(0.5f, 0.5f).clientTrackingRange(16).updateInterval(1));

    /** Packs of resourcepacks/ whose data the server of this game reads as well, from the next /reload on. */
    static volatile Set<String> packs = Set.of();

    public TestMod(IEventBus modBus) {
        modBus.addListener(AddPackFindersEvent.class, e -> {
            if (e.getPackType() == PackType.SERVER_DATA) {
                var folder = new FolderRepositorySource(FMLPaths.GAMEDIR.get().resolve("resourcepacks"), PackType.SERVER_DATA,
                        PackSource.WORLD, new DirectoryValidator(path -> false));
                e.addRepositorySource(found -> folder.loadPacks(pack -> {
                    if (packs.contains(pack.getId())) {
                        found.accept(pack);
                    }
                }));
            }
        });
        ENTITIES.register(modBus);
        ModelMobs.register(modBus, MOD_ID + ":mob", TestMob::new);
        TestCommand.register();
    }
}
