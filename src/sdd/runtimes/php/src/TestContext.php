<?php

declare(strict_types=1);

namespace Sdd;

/** What a test gets: the guards of contracts, and the services of tests/wiring.yaml. */
final class TestContext
{
    public function __construct(
        private readonly Plan $plan,
        private readonly Talk $talk,
        private readonly ?int $feature,
    ) {
    }

    /** A guard enforcing contract `$name` ("place_order" or "feature:place_order"). */
    public function contract(string $name): ContractGuard
    {
        return $this->plan->contract($name, $this->feature, $this->talk);
    }

    /** A guard that uses a command, a server, an event or a file as its user does. */
    public function interface(string $name, At $at = new At()): InterfaceGuard
    {
        return $this->plan->interface($name, $at, $this->feature, $this->talk);
    }

    /** A service of tests/wiring.yaml: its address, what it answers and what it got. */
    public function service(string $name): Service
    {
        return new Service($name, $this->talk);
    }
}
