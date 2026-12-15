<?php

declare(strict_types=1);

namespace Sdd;

/**
 * Binds a spec state machine to your code. Every (from, to) pair is tried: allowed
 * transitions must succeed, all others must fail (throw) without changing the state.
 */
interface StateMachine
{
    /** An entity in `$state` (an object: apply() changes it in place). */
    public function start(string $state): object;

    /** Attempt the transition; throw an exception if it is refused. */
    public function apply(object $entity, string $target): void;

    /** The entity's current state. */
    public function stateOf(object $entity): string;
}
