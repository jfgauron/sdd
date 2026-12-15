<?php

declare(strict_types=1);

namespace Sdd;

/** What a requirement test gets: the effects recorder and contract guards. */
final class TestContext
{
    public function __construct(
        private readonly Plan $plan,
        private readonly Effects $effects,
        private readonly ?int $feature,
    ) {
    }

    /** The test's side-effect recorder (one per test). */
    public function effects(): Effects
    {
        return $this->effects;
    }

    /** A guard enforcing contract `$name` ("place_order" or "feature:place_order"). */
    public function contract(string $name): ContractGuard
    {
        try {
            [$spec, $id] = $this->plan->index->resolveIn($name, 'contracts', $this->feature);
        } catch (ConfigurationError $e) {
            throw new Failure($e->getMessage());
        }
        return new ContractGuard($this->plan->index->spec($spec), $id);
    }
}
