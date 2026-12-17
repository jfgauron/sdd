<?php

declare(strict_types=1);

namespace Sdd;

/** What the code of the feature takes in: `path` for a file, `payload` and `headers` for an event. */
final class Delivery
{
    /** @param array<string, mixed> $headers */
    public function __construct(
        public readonly ?string $path,
        public readonly mixed $payload,
        public readonly array $headers,
    ) {
    }
}
