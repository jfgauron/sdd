<?php

declare(strict_types=1);

namespace Sdd;

/** Coverage status of one spec item: passed, failed, skipped, missing or unproven. */
final class CoverageLine
{
    public function __construct(
        public readonly string $feature,
        public readonly string $item,
        public readonly string $status,
        public readonly string $detail,
    ) {
    }
}
