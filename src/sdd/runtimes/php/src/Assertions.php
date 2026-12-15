<?php

declare(strict_types=1);

namespace Sdd;

use PHPUnit\Framework\Assert;

/** @internal Counts a passed spec check as a PHPUnit assertion (so the test is not "risky"). */
final class Assertions
{
    public static function passed(): void
    {
        Assert::assertTrue(true);
    }
}
