<?php

declare(strict_types=1);

namespace Sdd;

/** The result of a run. */
final class Report
{
    /**
     * @param array<string, Outcome> $outcomes test name => outcome
     * @param list<CoverageLine> $coverage
     * @param list<string> $features in spec order
     */
    public function __construct(
        public readonly array $outcomes,
        public readonly array $coverage,
        public readonly array $features,
        public readonly bool $testsFailed,
        public readonly bool $strictFailed,
        public readonly bool $strictNotEnforced,
    ) {
    }

    public function outcome(string $test): ?Outcome
    {
        return $this->outcomes[$test] ?? null;
    }

    public function exitCode(): int
    {
        return $this->testsFailed || $this->strictFailed ? 1 : 0;
    }

    /** The coverage report printed after the tests. */
    public function render(): string
    {
        $out = "\n----------------------------- sdd spec coverage -----------------------------\n";
        foreach ($this->features as $feature) {
            $lines = array_values(array_filter($this->coverage, static fn ($l) => $l->feature === $feature));
            $covered = count(array_filter($lines, static fn ($l) => $l->status === 'passed'));
            $out .= sprintf("%s: %d/%d spec items covered\n", $feature, $covered, count($lines));
            foreach ($lines as $line) {
                if ($line->status !== 'passed') {
                    $out .= sprintf("  %-8s %s  (%s)\n", $line->status, $line->item, $line->detail);
                }
            }
        }
        if ($this->strictFailed) {
            $out .= "strict: some spec items are not covered by a passing test\n";
        } elseif ($this->strictNotEnforced) {
            $out .= "strict not enforced: tests were filtered\n";
        }
        return $out;
    }
}
