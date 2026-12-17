<?php

declare(strict_types=1);

namespace Sdd;

use Sdd\Ir\Index;

/**
 * Binds the specs to your code. Return one from your SpecTestCase's `runner()`:
 *
 *     return Runner::new()
 *         ->specs(['spec'])
 *         ->strict()
 *         ->rule('BR-001', fn (Row $row) => ['status' => approve($row->get('total_cents'))])
 *         ->stateMachine('order', new OrderLifecycle())
 *         ->performance('place_order', function () { $svc = setup(); return fn () => $svc->placeOrder(...); })
 *         ->authorization('place_order', fn (string $role, TestContext $ctx) => $ctx->interface('place_order')->use(inputs($role)));
 *
 * Errors are matched to the spec's error catalog by code: throw an exception with an
 * `errorCode()` method (or a public `errorCode` property) returning e.g. "CART_EMPTY".
 */
final class Runner
{
    /** @var list<string> */
    private array $specPaths = ['spec'];
    private bool $strict = false;
    private int $perfRuns = 30;
    private ?Index $index = null;
    private ?string $root = null;
    /** @var list<array{string, \Closure}> */
    private array $rules = [];
    /** @var list<array{string, StateMachine}> */
    private array $states = [];
    /** @var list<array{string, \Closure}> */
    private array $performance = [];
    /** @var list<array{string, \Closure}> */
    private array $authorization = [];
    /** @var list<array{list<string>, string, \Closure}> */
    private array $tests = [];
    private ?Plan $plan = null;

    public static function new(): self
    {
        return new self();
    }

    /** @param list<string> $paths spec files or directories, relative to the root (default ["spec"]) */
    public function specs(array $paths): self
    {
        $this->specPaths = array_values($paths);
        return $this;
    }

    /** The project root, where `sdd export` runs (default: the current directory). */
    public function root(string $dir): self
    {
        $this->root = $dir;
        return $this;
    }

    public function hasRoot(): bool
    {
        return $this->root !== null;
    }

    /** Use an already exported spec document instead of running `sdd export`. */
    public function withIrJson(string $json): self
    {
        $this->index = Index::fromJson($json);
        return $this;
    }

    /** Fail the run when a spec item has no passing test (not enforced on filtered runs). */
    public function strict(bool $strict = true): self
    {
        $this->strict = $strict;
        return $this;
    }

    public function isStrict(): bool
    {
        return $this->strict;
    }

    /** Timed runs per performance budget (default 30). */
    public function perfRuns(int $runs): self
    {
        $this->perfRuns = max(1, $runs);
        return $this;
    }

    /**
     * Bind a business rule: `$fn(Row $row)` is called once per decision-table row and
     * returns the outputs (`['sign' => 'zero']`), or throws the error the row expects.
     */
    public function rule(string $id, callable $fn): self
    {
        $this->rules[] = [$id, \Closure::fromCallable($fn)];
        return $this;
    }

    /** Bind a state machine: every (from, to) pair is tried. */
    public function stateMachine(string $name, StateMachine $machine): self
    {
        $this->states[] = [$name, $machine];
        return $this;
    }

    /** Bind a performance budget: `$factory()` does the setup and returns the callable to time. */
    public function performance(string $contract, callable $factory): self
    {
        $this->performance[] = [$contract, \Closure::fromCallable($factory)];
        return $this;
    }

    /**
     * Bind the authorization matrix for a contract: `$fn(string $role, TestContext $ctx)`
     * uses it as `$role` with otherwise valid inputs, and throws if the call is refused.
     * For an interface, `$fn` can return the answer. Use the contract through `$ctx`: a
     * refused call must have no side effects.
     */
    public function authorization(string $contract, callable $fn): self
    {
        $this->authorization[] = [$contract, \Closure::fromCallable($fn)];
        return $this;
    }

    /** What a test gets, for the bindings of a rule, which get none. */
    public function context(): TestContext
    {
        return $this->plan?->current()
            ?? throw new ConfigurationError('->context(): use it inside a binding, when the runner runs');
    }

    /**
     * Register a test that verifies one spec item ("FR-001") or several (["FR-001", "FR-002"]).
     * `$fn(TestContext $ctx)` throws to fail. When it passes, sdd compares what left the
     * program with the side_effects of its requirements, and requires that each answer of an
     * interface was checked with expect(). In PHPUnit, prefer a test method marked #[Spec('FR-001')].
     *
     * @param string|list<string> $ids
     */
    public function test(string|array $ids, string $name, callable $fn): self
    {
        $this->tests[] = [(array) $ids, $name, \Closure::fromCallable($fn)];
        return $this;
    }

    /**
     * Resolve everything against the specs. Unknown IDs are a ConfigurationError.
     *
     * @param array<string, list<string>> $methodTests test name => IDs, for tests run elsewhere (PHPUnit methods)
     */
    public function plan(array $methodTests = []): Plan
    {
        $cli = new Cli($this->specPaths, $this->root ?? (getcwd() ?: '.'));
        $index = $this->index ?? Index::export($cli);
        $plan = $this->plan = new Plan($index, $this->strict, $this->perfRuns, $cli);
        $problems = [];

        $bind = static function (array $bindings, string $section, string $method) use ($index, &$problems): array {
            $bound = [];
            foreach ($bindings as [$name, $binding]) {
                try {
                    [$spec, $id] = $index->resolveIn($name, $section);
                    $bound["{$spec}\0{$id}"] = $binding;
                } catch (ConfigurationError $e) {
                    $problems[] = sprintf("->%s('%s'): %s", $method, $name, $e->getMessage());
                }
            }
            return $bound;
        };
        $rules = $bind($this->rules, 'rules', 'rule');
        $states = $bind($this->states, 'states', 'stateMachine');
        $perf = $bind($this->performance, 'performance', 'performance');
        $authz = $bind($this->authorization, 'contracts', 'authorization');

        $plan->addGenerated($rules, $states, $perf, $authz);

        foreach ($this->tests as [$ids, $name, $fn]) {
            try {
                $plan->addTest($name, $ids, $fn);
            } catch (ConfigurationError $e) {
                $problems[] = sprintf("->test(%s, '%s'): %s", self::shownIds($ids), $name, $e->getMessage());
            }
        }
        foreach ($methodTests as $name => $ids) {
            try {
                $plan->addMethod((string) $name, $ids);
            } catch (ConfigurationError $e) {
                $problems[] = sprintf('#[Spec(%s)] on %s: %s', self::shownIds($ids), $name, $e->getMessage());
            }
        }

        if ($problems !== []) {
            throw new ConfigurationError("invalid spec references:\n  " . implode("\n  ", $problems));
        }
        return $plan;
    }

    /**
     * Run every test here (no PHPUnit) and return the report; `$filter` keeps tests whose
     * name contains it. Prints nothing unless `$print`.
     */
    public function execute(?string $filter = null, bool $print = false): Report
    {
        $plan = $this->plan();
        $outcomes = [];
        foreach ($plan->cases as $name => $case) {
            if ($filter !== null && !str_contains($name, $filter)) {
                continue;
            }
            if ($case['body'] === null) {
                $outcomes[$name] = Outcome::skipped((string) $case['skip']);
                continue;
            }
            try {
                $plan->run($name);
                $outcomes[$name] = Outcome::passed();
            } catch (\Throwable $e) {
                $outcomes[$name] = Outcome::failed($e->getMessage());
            }
        }
        $failed = (bool) array_filter($outcomes, static fn (Outcome $o) => $o->status === Outcome::FAILED);
        $report = $plan->report($outcomes, [], $failed, $filter !== null);
        if ($print) {
            echo $report->render();
        }
        return $report;
    }

    /** @param list<string> $ids */
    private static function shownIds(array $ids): string
    {
        return implode(', ', array_map(static fn ($id) => "'{$id}'", $ids));
    }
}
