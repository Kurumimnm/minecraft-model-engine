package io.github.kurumimnm.modelengine.engine.mob;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import io.github.kurumimnm.modelengine.engine.animation.Locomotion;
import io.github.kurumimnm.modelengine.engine.model.Fields;
import io.github.kurumimnm.modelengine.engine.model.ModelFiles;
import io.github.kurumimnm.modelengine.engine.model.ModelFormatException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import net.minecraft.resources.Identifier;
import net.minecraft.util.Mth;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.level.Level;
import org.jspecify.annotations.Nullable;

/**
 * {@code mob.json}: how a model lives. Its numbers can be changed in a pack; nothing of it is compiled in.
 *
 * @param still clips in which neither the head turns nor the feet are set, such as being rolled up
 */
public record MobDefinition(Kind kind, boolean flying, float health, float walkSpeed, float chaseSpeed, float damage, float armor, float firmness, float sight,
                            int cooldown, int experience, Clips clips, List<Attack> attacks, Map<String, Float> weak, @Nullable Look look, List<Leg> legs, Set<String> still) {
    public enum Kind {
        /** attacks players it sees */
        HOSTILE,
        /** strikes back */
        NEUTRAL,
        /** runs away */
        PASSIVE
    }

    /** Names of clips; null where the model has none. The speeds are those at which the feet fit the ground. */
    public record Clips(String idle, String walk, float walkSpeed, String run, float runSpeed, String turnLeft, String turnRight, @Nullable String death, float deathSeconds) {
        public Locomotion steps(boolean fast, boolean right) {
            return new Locomotion(idle, fast ? run : walk, right ? turnRight : turnLeft, 0.25f, fast ? runSpeed : walkSpeed, 0.3f, 40);
        }
    }

    /**
     * @param timeline what is played; its damage window says when it hurts
     * @param parts    hitboxes that hurt; the name of a part also stands for its pieces (head, head_2)
     * @param damage   times the damage of the mob
     * @param reach    blocks between both boxes at which it begins
     * @param extra    blocks by which the parts reach further than they look
     */
    public record Attack(Identifier timeline, List<String> parts, float damage, float reach, float extra) {
        public boolean has(String part) {
            return parts.isEmpty() || parts.stream().anyMatch(p -> named(part, p));
        }
    }

    /** What turns towards something: bones from the neck to the head, and the hitboxes that go with them. Degrees. */
    public record Look(List<String> bones, float[] pivot, List<String> parts, float yaw, float pitch) {
        public boolean has(String part) {
            return parts.stream().anyMatch(p -> named(part, p));
        }

        /** How far the head of an entity is turned away from its body: yaw and pitch in degrees, as the game counts them. */
        public float[] turn(LivingEntity e, float partialTick) {
            float body = Mth.rotLerp(partialTick, e.yBodyRotO, e.yBodyRot);
            return new float[] {Mth.clamp(Mth.wrapDegrees(e.getViewYRot(partialTick) - body), -yaw, yaw), Mth.clamp(e.getViewXRot(partialTick), -pitch, pitch)};
        }
    }

    /** A leg that can be set on uneven ground. @param tip where it touches the ground at rest, in model space */
    public record Leg(String upper, String lower, @Nullable String foot, float[] tip) {
    }

    public static final ModelFiles<MobDefinition> SERVER = new ModelFiles<>("mob", "mob settings (server)", MobDefinition::parse);
    public static final ModelFiles<MobDefinition> CLIENT = new ModelFiles<>("mob", "mob settings (client)", MobDefinition::parse);

    public static @Nullable MobDefinition get(Level level, @Nullable Identifier model) {
        return (level.isClientSide() ? CLIENT : SERVER).get(model);
    }

    static boolean named(String part, String name) {
        return part.equals(name) || part.startsWith(name + "_") && part.substring(name.length() + 1).chars().allMatch(Character::isDigit);
    }

    /** Times the damage when this part is hit. */
    public float weakness(String part) {
        for (Map.Entry<String, Float> e : weak.entrySet()) {
            if (named(part, e.getKey())) {
                return e.getValue();
            }
        }
        return 1;
    }

    public static MobDefinition parse(String name, JsonElement json) throws ModelFormatException {
        Fields f = new Fields(json, name);
        if (f.whole("schemaVersion", 0, 1 << 20) != 1) {
            throw f.error("schemaVersion", "only 1 is known");
        }
        f.text("model", "");
        Kind kind = Kind.valueOf(f.word("kind", "hostile", "neutral", "passive").toUpperCase(java.util.Locale.ROOT));
        Fields c = new Fields(f.get("clips"), f.where("clips"));
        String idle = c.text("idle", "idle");
        String walk = c.text("walk", idle);
        float walkSpeed = c.number("walkSpeed", 1, 0.05f, 64);
        Clips clips = new Clips(idle, walk, walkSpeed, c.text("run", walk), c.number("runSpeed", walkSpeed, 0.05f, 64), c.text("turnLeft", idle), c.text("turnRight", idle),
                c.has("death") ? c.text("death") : null, c.number("deathSeconds", 1, 0.05f, 20));
        c.finish();
        List<Attack> attacks = new ArrayList<>();
        for (JsonElement e : f.array("attacks")) {
            Fields a = new Fields(e, f.where("attacks"));
            Identifier t = Identifier.tryParse(a.text("timeline"));
            if (t == null) {
                throw a.error("timeline", "not a name");
            }
            attacks.add(new Attack(t, names(a, "parts"), a.number("damage", 1, 0, 100), a.number("reach", 1.5f, 0, 64), a.number("extra", 0.4f, 0, 16)));
            a.finish();
        }
        Map<String, Float> weak = new LinkedHashMap<>();
        if (f.has("weak")) {
            JsonElement w = f.get("weak");
            if (!w.isJsonObject()) {
                throw f.error("weak", "an object is needed");
            }
            for (Map.Entry<String, JsonElement> e : w.getAsJsonObject().entrySet()) {
                weak.put(e.getKey(), Fields.number(e.getValue(), f.where("weak"), 0, 100));
            }
        }
        Look look = null;
        if (f.has("look")) {
            Fields l = new Fields(f.get("look"), f.where("look"));
            look = new Look(names(l, "bones"), l.vector("pivot", new float[] {0, 0, 0}, 1024), names(l, "parts"), l.number("yaw", 60, 0, 180), l.number("pitch", 40, 0, 90));
            l.finish();
        }
        List<Leg> legs = new ArrayList<>();
        if (f.has("legs")) {
            for (JsonElement e : f.array("legs")) {
                Fields l = new Fields(e, f.where("legs"));
                legs.add(new Leg(l.text("upper"), l.text("lower"), l.has("foot") ? l.text("foot") : null, l.vector("tip", new float[] {0, 0, 0}, 1024)));
                l.finish();
            }
        }
        MobDefinition d = new MobDefinition(kind, f.flag("flying", false), f.number("health", 20, 1, 1024), f.number("walkSpeed", 1, 0.05f, 20), f.number("chaseSpeed", 3, 0.05f, 30),
                f.number("damage", 3, 0, 2048), f.number("armor", 0, 0, 30), f.number("knockbackResistance", 0, 0, 1), f.number("sight", 16, 1, 128),
                f.whole("cooldown", 20, 0, 1200), f.whole("experience", 5, 0, 10000), clips, List.copyOf(attacks), Map.copyOf(weak), look, List.copyOf(legs),
                Set.copyOf(names(f, "still")));
        f.finish();
        return d;
    }

    private static List<String> names(Fields f, String name) throws ModelFormatException {
        if (!f.has(name)) {
            return List.of();
        }
        JsonArray a = f.array(name);
        List<String> out = new ArrayList<>();
        for (JsonElement e : a) {
            if (!e.isJsonPrimitive()) {
                throw f.error(name, "names are needed");
            }
            out.add(e.getAsString());
        }
        return List.copyOf(out);
    }
}
