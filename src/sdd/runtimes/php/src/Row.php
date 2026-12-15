<?php

declare(strict_types=1);

namespace Sdd;

/** One decision-table row's inputs. */
final class Row
{
    /** @param array<string, mixed> $values */
    public function __construct(public readonly string $case, private readonly array $values)
    {
    }

    /** The input `$name`; fails the test if the row has no such input. */
    public function get(string $name): mixed
    {
        if (!array_key_exists($name, $this->values)) {
            throw new Failure("{$this->case}: no input named `{$name}`");
        }
        return $this->values[$name];
    }

    public function value(string $name): mixed
    {
        return $this->values[$name] ?? null;
    }

    /** @return array<string, mixed> */
    public function all(): array
    {
        return $this->values;
    }
}
