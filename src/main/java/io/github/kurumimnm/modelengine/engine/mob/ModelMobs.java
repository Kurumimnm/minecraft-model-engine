package io.github.kurumimnm.modelengine.engine.mob;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.MobCategory;
import net.minecraft.world.item.CreativeModeTabs;
import net.minecraft.world.item.SpawnEggItem;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.neoforge.event.BuildCreativeModeTabContentsEvent;
import net.neoforged.neoforge.event.entity.EntityAttributeCreationEvent;
import net.neoforged.neoforge.registries.DeferredHolder;
import net.neoforged.neoforge.registries.DeferredItem;
import net.neoforged.neoforge.registries.DeferredRegister;

/** Registers a mob with everything around it: the entity, its attributes, its renderer and a spawn egg. */
public final class ModelMobs {
    /** What came of a registration. The entity is there after the registry events. */
    public record Entry<T extends ModelMob>(DeferredHolder<EntityType<?>, EntityType<T>> type, DeferredItem<SpawnEggItem> egg) {
    }

    private static final List<Entry<?>> ALL = new CopyOnWriteArrayList<>();

    private ModelMobs() {
    }

    /** All that were registered here; the client gives each a renderer. */
    public static List<Entry<?>> all() {
        return List.copyOf(ALL);
    }

    /**
     * Call it in the constructor of the mod.
     *
     * @param id the entity, which is also the model it wears, such as mymod:statue
     */
    public static <T extends ModelMob> Entry<T> register(IEventBus modBus, String id, EntityType.EntityFactory<T> factory) {
        Identifier name = Identifier.parse(id);
        DeferredRegister.Entities entities = DeferredRegister.createEntities(name.getNamespace());
        DeferredRegister.Items items = DeferredRegister.createItems(name.getNamespace());
        // the real size comes from the model. Hostile ones are not counted with the monsters, because only the pack knows the kind
        DeferredHolder<EntityType<?>, EntityType<T>> type = entities.registerEntityType(name.getPath(), factory, MobCategory.CREATURE,
                b -> b.sized(0.9f, 1.4f).clientTrackingRange(10));
        DeferredItem<SpawnEggItem> egg = items.registerItem(name.getPath() + "_spawn_egg", p -> new SpawnEggItem(p.spawnEgg(type.get())));
        entities.register(modBus);
        items.register(modBus);
        modBus.addListener(EntityAttributeCreationEvent.class, e -> e.put(type.get(), ModelMob.createAttributes().build()));
        modBus.addListener(BuildCreativeModeTabContentsEvent.class, e -> {
            if (e.getTabKey() == CreativeModeTabs.SPAWN_EGGS) {
                e.accept(egg);
            }
        });
        Entry<T> entry = new Entry<>(type, egg);
        ALL.add(entry);
        return entry;
    }

}
