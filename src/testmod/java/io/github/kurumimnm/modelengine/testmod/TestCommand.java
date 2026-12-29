package io.github.kurumimnm.modelengine.testmod;

import com.mojang.brigadier.arguments.FloatArgumentType;
import com.mojang.brigadier.arguments.IntegerArgumentType;
import com.mojang.brigadier.builder.RequiredArgumentBuilder;
import com.mojang.brigadier.context.CommandContext;
import com.mojang.brigadier.exceptions.CommandSyntaxException;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.engine.combat.PerformancePayload.Target;
import io.github.kurumimnm.modelengine.engine.combat.TimelineDefinition.Event;
import io.github.kurumimnm.modelengine.engine.combat.TimelineRun;
import io.github.kurumimnm.modelengine.engine.combat.Timelines;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.commands.arguments.EntityArgument;
import net.minecraft.commands.arguments.IdentifierArgument;
import net.minecraft.commands.arguments.coordinates.Vec3Argument;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.Entity;
import net.neoforged.neoforge.common.NeoForge;
import net.neoforged.neoforge.event.EventHooks;
import net.neoforged.neoforge.event.RegisterCommandsEvent;
import net.neoforged.neoforge.event.tick.LevelTickEvent;

/**
 * Drives timelines from scripts. {@code freeze} stops the world after that many ticks, 0 for never.
 * <pre>
 * /mtest start entity timeline freeze [target]
 * /mtest play effect x y z yaw ticks seed freeze
 * /mtest stop entity      interrupt
 * /mtest again entity     send the start once more to everybody
 * </pre>
 */
final class TestCommand {
    private static long freezeAt = -1;

    private TestCommand() {
    }

    static void register() {
        NeoForge.EVENT_BUS.addListener(RegisterCommandsEvent.class, e -> e.getDispatcher().register(Commands.literal("mtest")
                .requires(Commands.hasPermission(Commands.LEVEL_GAMEMASTERS))
                .then(Commands.literal("start").then(entity().then(id("timeline").then(whole("freeze")
                        .executes(c -> start(c, Target.NONE))
                        .then(Commands.argument("target", EntityArgument.entity())
                                .executes(c -> start(c, new Target(EntityArgument.getEntity(c, "target").getId(), null))))))))
                .then(Commands.literal("play").then(id("effect").then(Commands.argument("at", Vec3Argument.vec3())
                        .then(Commands.argument("yaw", FloatArgumentType.floatArg()).then(whole("ticks").then(whole("seed")
                                .then(whole("freeze").executes(TestCommand::play))))))))
                .then(Commands.literal("stop").then(entity().executes(c -> {
                    Timelines.interrupt(EntityArgument.getEntity(c, "entity"));
                    return 1;
                })))
                .then(Commands.literal("again").then(entity().executes(c -> {
                    for (ServerPlayer p : c.getSource().getLevel().players()) {
                        EventHooks.onStartEntityTracking(EntityArgument.getEntity(c, "entity"), p);
                    }
                    return 1;
                })))));
        NeoForge.EVENT_BUS.addListener(LevelTickEvent.Post.class, e -> {
            if (freezeAt >= 0 && e.getLevel() instanceof ServerLevel level && level.getGameTime() >= freezeAt) {
                freezeAt = -1;
                level.getServer().tickRateManager().setFrozen(true);
            }
        });
    }

    private static RequiredArgumentBuilder<CommandSourceStack, ?> entity() {
        return Commands.argument("entity", EntityArgument.entity());
    }

    private static RequiredArgumentBuilder<CommandSourceStack, ?> id(String name) {
        return Commands.argument(name, IdentifierArgument.id());
    }

    private static RequiredArgumentBuilder<CommandSourceStack, Integer> whole(String name) {
        return Commands.argument(name, IntegerArgumentType.integer());
    }

    private static void freeze(CommandContext<CommandSourceStack> c) {
        int after = IntegerArgumentType.getInteger(c, "freeze");
        freezeAt = after == 0 ? -1 : c.getSource().getLevel().getGameTime() + after;
    }

    private static int start(CommandContext<CommandSourceStack> c, Target target) throws CommandSyntaxException {
        Entity owner = EntityArgument.getEntity(c, "entity");
        ServerLevel level = c.getSource().getLevel();
        long begin = level.getGameTime();
        // stands in for a fight: says what would happen, hurts nobody
        Timelines.Running r = Timelines.start(owner, IdentifierArgument.getId(c, "timeline"), target, new TimelineRun.Listener() {
            @Override
            public void event(Event e) {
                ModelEngine.LOGGER.info("CHECK timeline {} {} {}", level.getGameTime() - begin, e.type(), e.name());
            }

            @Override
            public void ended(boolean interrupted) {
                ModelEngine.LOGGER.info("CHECK timeline {} {}", level.getGameTime() - begin, interrupted ? "INTERRUPTED" : "FINISHED");
            }
        });
        freeze(c);
        return r == null ? 0 : 1;
    }

    private static int play(CommandContext<CommandSourceStack> c) {
        Timelines.play(c.getSource().getLevel(), Vec3Argument.getVec3(c, "at"), FloatArgumentType.getFloat(c, "yaw"),
                IdentifierArgument.getId(c, "effect"), IntegerArgumentType.getInteger(c, "ticks"),
                IntegerArgumentType.getInteger(c, "seed"), Target.NONE);
        freeze(c);
        return 1;
    }
}
