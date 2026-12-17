<?php

declare(strict_types=1);

namespace Sdd\Tests;

use Sdd\Row;
use Sdd\TestContext;

/** The code under test for tests/fixtures/calc.spec.yaml. */
final class Calc
{
    /** Writes added.log in `$directory`, if there is one. */
    public static function add(int $a, int $b, ?string $directory = null, string $role = 'user'): int
    {
        if ($role !== 'user') {
            throw new CalcError('FORBIDDEN');
        }
        if ($a >= 1000 || $b >= 1000) {
            throw new CalcError('TOO_BIG');
        }
        if ($directory !== null) {
            file_put_contents("{$directory}/added.log", 'x');
        }
        return $a + $b;
    }

    /** Calls `$fn($directory)` as the contract `add`, in a new directory. */
    public static function inDirectory(TestContext $ctx, callable $fn): mixed
    {
        return TemporaryDirectory::use(
            static fn (string $directory) => $ctx->contract('add')->in($directory)
                ->call(['a' => 1, 'b' => 2], static fn () => $fn($directory)),
        );
    }

    public static function sign(int $n): string
    {
        return match (true) {
            $n >= 1000 => throw new CalcError('TOO_BIG'),
            $n < 0 => 'negative',
            $n === 0 => 'zero',
            default => 'positive',
        };
    }

    /** @return array{sign: string} */
    public static function rule(Row $row): array
    {
        return ['sign' => self::sign($row->get('n'))];
    }
}
