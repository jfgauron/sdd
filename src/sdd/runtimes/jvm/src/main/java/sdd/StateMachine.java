package sdd;

/**
 * Binds a spec state machine to your code. Every (from, to) pair is tried: allowed
 * transitions must succeed, all others must fail (throw) without changing the state.
 *
 * @param <E> the entity (mutable: {@link #apply} changes it in place)
 */
public interface StateMachine<E> {
    /** An entity in {@code state}. */
    E start(String state);

    /** Attempt the transition; throw if it is refused. */
    void apply(E entity, String target) throws Exception;

    /** The entity's current state. */
    String stateOf(E entity);
}
