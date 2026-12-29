package io.github.kurumimnm.modelengine.engine.combat;

import io.github.kurumimnm.modelengine.ModelEngine;
import java.util.List;
import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.network.codec.ByteBufCodecs;
import net.minecraft.network.codec.StreamCodec;
import net.minecraft.network.protocol.common.custom.CustomPacketPayload;
import net.minecraft.resources.Identifier;
import net.minecraft.world.phys.Vec3;
import org.jspecify.annotations.Nullable;

/** The visible half of a timeline. Carries no damage, so a client learns nothing about it and decides nothing. */
public final class PerformancePayload {
    private PerformancePayload() {
    }

    /**
     * @param tick counted from the start
     * @param name a clip of the model, or the id of an effect
     */
    public record Cue(int tick, boolean animation, String name, @Nullable String socket) {
    }

    /**
     * @param id the same for every copy, so a second one changes nothing
     * @param startTime game time of the first tick; whoever arrives late starts in the middle
     * @param owner entity id, or -1 for a fixed place
     */
    public record Start(long id, long startTime, int durationTicks, long seed, int owner, Vec3 position, float yaw,
                        Target target, List<Cue> cues) implements CustomPacketPayload {
        public static final Type<Start> TYPE = new Type<>(Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, "start"));
        public static final StreamCodec<FriendlyByteBuf, Start> CODEC = StreamCodec.ofMember(Start::write, Start::read);

        private static final StreamCodec<FriendlyByteBuf, List<Cue>> CUES = StreamCodec.<FriendlyByteBuf, Cue>of((b, c) -> {
            b.writeVarInt(c.tick);
            b.writeBoolean(c.animation);
            b.writeUtf(c.name);
            b.writeNullable(c.socket, ByteBufCodecs.STRING_UTF8);
        }, b -> new Cue(b.readVarInt(), b.readBoolean(), b.readUtf(), b.readNullable(ByteBufCodecs.STRING_UTF8)))
                .apply(ByteBufCodecs.list(256));

        private void write(FriendlyByteBuf b) {
            b.writeVarLong(id).writeVarLong(startTime).writeVarInt(durationTicks).writeLong(seed);
            b.writeVarInt(owner);
            Vec3.STREAM_CODEC.encode(b, position);
            b.writeFloat(yaw);
            b.writeVarInt(target.entity());
            b.writeNullable(target.position(), Vec3.STREAM_CODEC);
            CUES.encode(b, cues);
        }

        private static Start read(FriendlyByteBuf b) {
            return new Start(b.readVarLong(), b.readVarLong(), b.readVarInt(), b.readLong(), b.readVarInt(),
                    Vec3.STREAM_CODEC.decode(b), b.readFloat(),
                    new Target(b.readVarInt(), b.readNullable(Vec3.STREAM_CODEC)),
                    CUES.decode(b));
        }

        @Override
        public Type<Start> type() {
            return TYPE;
        }
    }

    /** Broken off. The natural end needs no message. */
    public record Stop(long id) implements CustomPacketPayload {
        public static final Type<Stop> TYPE = new Type<>(Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, "stop"));
        public static final StreamCodec<FriendlyByteBuf, Stop> CODEC =
                StreamCodec.ofMember((p, b) -> b.writeVarLong(p.id), b -> new Stop(b.readVarLong()));

        @Override
        public Type<Stop> type() {
            return TYPE;
        }
    }

    /** What is aimed at: an entity that may move (its id, or -1), a point, or nothing. */
    public record Target(int entity, @Nullable Vec3 position) {
        public static final Target NONE = new Target(-1, null);
    }
}
