<?php

declare(strict_types=1);

namespace Sdd\Tests;

use Sdd\Effects;
use Sdd\Row;

/** The code under test for tests/fixtures/calc.spec.yaml. */
final class Calc
{
    public static function add(int $a, int $b, ?Effects $events = null, string $role = 'user'): int
    {
        if ($role !== 'user') {
            throw new CalcError('FORBIDDEN');
        }
        if ($a >= 1000 || $b >= 1000) {
            throw new CalcError('TOO_BIG');
        }
        $events?->event('Added');
        return $a + $b;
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
