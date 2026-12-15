<?php

declare(strict_types=1);

namespace Sdd;

use PHPUnit\Framework\AssertionFailedError;

/** A spec violation found by a guard, the effects recorder or a generated test. */
final class Failure extends AssertionFailedError
{
}
