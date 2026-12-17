<?php

declare(strict_types=1);

namespace Sdd;

use PHPUnit\Framework\AssertionFailedError;

/** A spec violation found by sdd: in a guard, in a generated test, or in what left the program. */
final class Failure extends AssertionFailedError
{
}
