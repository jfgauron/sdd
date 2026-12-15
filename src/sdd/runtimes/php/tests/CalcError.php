<?php

declare(strict_types=1);

namespace Sdd\Tests;

final class CalcError extends \DomainException
{
    public function __construct(public readonly string $errorCode)
    {
        parent::__construct("calc error {$errorCode}");
    }
}
