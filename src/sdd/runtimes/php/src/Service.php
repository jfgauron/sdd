<?php

declare(strict_types=1);

namespace Sdd;

/**
 * A service of tests/wiring.yaml. Get one with `$this->service('name')`. What a test does
 * there is its setup, not a side effect.
 */
final class Service
{
    public function __construct(private readonly string $name, private readonly Talk $talk)
    {
    }

    /** Where the test can prepare or read it. */
    public function address(): string
    {
        return $this->talk->ask('service', ['service' => $this->name])['address'];
    }

    /**
     * What a fake answers in this test: `answer('charge', ['status' => 402])`. With several,
     * each request gets the next one; the last one is for all that follow.
     *
     * @param array<string, mixed> ...$answers
     */
    public function answer(string $operation, array ...$answers): void
    {
        $this->talk->ask('service', [
            'service' => $this->name,
            'operation' => $operation,
            'answers' => array_map(static fn (array $answer) => (object) $answer, array_values($answers)),
        ]);
    }

    /**
     * What arrived in this test: a call has `operation`, `request` and `body`; an event has
     * `event` and `body`.
     *
     * @return list<array<string, mixed>>
     */
    public function received(): array
    {
        return $this->talk->ask('service', ['service' => $this->name, 'received' => true])['received'];
    }
}
