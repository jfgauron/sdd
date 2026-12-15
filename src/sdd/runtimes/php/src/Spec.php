<?php

declare(strict_types=1);

namespace Sdd;

/**
 * Marks a test method with the spec items it verifies: `#[Spec('FR-001')]`, or several:
 * `#[Spec('FR-001', 'BR-002')]`. IDs may be qualified with the feature: `greeting:FR-001`.
 */
#[\Attribute(\Attribute::TARGET_METHOD)]
final class Spec
{
    /** @var list<string> */
    public readonly array $ids;

    public function __construct(string ...$ids)
    {
        $this->ids = array_values($ids);
    }
}
