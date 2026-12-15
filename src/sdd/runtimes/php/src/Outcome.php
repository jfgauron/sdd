<?php

declare(strict_types=1);

namespace Sdd;

/** Outcome of one test. */
final class Outcome
{
    public const PASSED = 'passed';
    public const FAILED = 'failed';
    public const SKIPPED = 'skipped';

    private function __construct(public readonly string $status, public readonly string $message = '')
    {
    }

    public static function passed(): self
    {
        return new self(self::PASSED);
    }

    public static function failed(string $message): self
    {
        return new self(self::FAILED, $message);
    }

    public static function skipped(string $reason): self
    {
        return new self(self::SKIPPED, $reason);
    }
}
