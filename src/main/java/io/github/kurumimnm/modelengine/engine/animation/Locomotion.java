package io.github.kurumimnm.modelengine.engine.animation;

import org.jspecify.annotations.Nullable;

/**
 * Picks idle, move or turn from how an object actually moves, and plays the steps as fast as it travels.
 * Moving comes from the game; this never moves anything itself.
 *
 * @param stride        blocks per second at which the move clip fits the ground
 * @param moveThreshold blocks per second from which it counts as moving
 * @param turnThreshold degrees per second from which it counts as turning on the spot
 */
public record Locomotion(String idle, String move, String turn, float fade, float stride, float moveThreshold,
                         float turnThreshold) {
    public void update(Animator animator, double now, float speed, float turnSpeed) {
        String next = next(animator.current(), speed, turnSpeed);
        animator.play(next, now, fade);
        animator.setSpeed(now, rate(next, speed));
    }

    /** The clip that fits, after the one that was playing. */
    public String next(@Nullable String was, float speed, float turnSpeed) {
        // leaving a state needs clearly less than entering it, so speeds near the limit do not flicker
        boolean moving = speed > moveThreshold * (move.equals(was) ? 0.6f : 1);
        boolean turning = Math.abs(turnSpeed) > turnThreshold * (turn.equals(was) ? 0.6f : 1);
        return moving ? move : turning ? turn : idle;
    }

    /** How fast that clip has to run. */
    public float rate(String clip, float speed) {
        return clip.equals(move) ? Math.clamp(speed / stride, 0.3f, 3) : 1;
    }
}
