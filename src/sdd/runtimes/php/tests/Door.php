<?php

declare(strict_types=1);

namespace Sdd\Tests;

use Sdd\StateMachine;

final class Door implements StateMachine
{
    public function __construct(private readonly bool $allowSame = false)
    {
    }

    public function start(string $state): object
    {
        return (object) ['state' => $state];
    }

    public function apply(object $entity, string $target): void
    {
        if ($entity->state === $target && !$this->allowSame) {
            throw new \RuntimeException('already there');
        }
        $entity->state = $target;
    }

    public function stateOf(object $entity): string
    {
        return $entity->state;
    }
}
