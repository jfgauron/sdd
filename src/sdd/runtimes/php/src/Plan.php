<?php

declare(strict_types=1);

namespace Sdd;

use Sdd\Ir\Index;
use Sdd\Ir\Spec;

/**
 * The tests generated from the specs and the coverage they give, once every binding
 * and test is resolved (see Runner::plan()).
 *
 * A coverage key is [feature, kind, name]; kind is requirement | outcome | rule |
 * state | performance | authorization.
 */
final class Plan
{
    /** @var array<string, array{keys: list<array{string, string, string}>, body: ?\Closure, skip: ?string, requirements?: list<string>, feature: ?int}> */
    public array $cases = [];

    /** @var array<string, array{keys: list<array{string, string, string}>, requirements: list<string>, feature: ?int}> */
    public array $methods = [];

    /** What the running case gets. */
    private ?TestContext $current = null;

    /** @var array<string, array{string, string, string, string}> each use of a contract: [test, feature, contract, outcome or ''] */
    private array $uses = [];
    /** @var array<string, true> "{test}\0{feature}:{requirement}": its side effects are the declared ones */
    private array $proven = [];
    /** @var array<string, string> the same key => why nobody knows that */
    private array $unproven = [];

    public function __construct(
        public readonly Index $index,
        public readonly bool $strict,
        private readonly int $perfRuns,
        private readonly Cli $cli,
    ) {
    }

    /** Run a case that has a body, then ask sdd what it saw. */
    public function run(string $case): void
    {
        $test = $this->cases[$case];
        $talk = $this->talk($case, $test['requirements'] ?? []);
        $this->current = new TestContext($this, $talk, $test['feature']);
        try {
            ($test['body'])($this->current, $talk);
        } catch (\Throwable $error) {
            $talk->abandon();
            throw $error;
        } finally {
            $this->current = null;
        }
        $this->finish($talk);
    }

    public function current(): ?TestContext
    {
        return $this->current;
    }

    /** @param list<string> $requirements */
    public function talk(string $test, array $requirements): Talk
    {
        return new Talk($test, $requirements, $this->cli);
    }

    /** The test of `$talk` passed: keep what it proved. A problem that sdd saw fails it. */
    public function finish(Talk $talk): void
    {
        $found = $talk->finish();
        foreach ($found['proven'] as $requirement) {
            $this->proven["{$talk->test}\0{$requirement}"] = true;
        }
        foreach ($found['unproven'] as $requirement => $why) {
            $this->unproven["{$talk->test}\0{$requirement}"] = $why;
        }
        if ($found['problems'] !== []) {
            throw new Failure(implode("\n", $found['problems']));
        }
    }

    /**
     * What the tests of this process showed, for the process that makes the report.
     *
     * @return array{array<string, mixed>, array<string, true>, array<string, string>}
     */
    public function shown(): array
    {
        return [$this->uses, $this->proven, $this->unproven];
    }

    /** @param array{array<string, mixed>, array<string, true>, array<string, string>} $shown */
    public function addShown(array $shown): void
    {
        $this->uses += $shown[0];
        $this->proven += $shown[1];
        $this->unproven += $shown[2];
    }

    /** A contract guard for the test of `$talk`. `$prefer` is the spec that breaks ties. */
    public function contract(string $name, ?int $prefer, Talk $talk): ContractGuard
    {
        [$spec, $id] = $this->findContract($name, $prefer);
        return new ContractGuard($spec, $id, $this->recorder($talk->test, $spec->feature, $id), $talk);
    }

    public function interface(string $name, At $at, ?int $prefer, Talk $talk): InterfaceGuard
    {
        [$spec, $id] = $this->findContract($name, $prefer);
        return new InterfaceGuard($spec, $id, $at, $this->recorder($talk->test, $spec->feature, $id), $talk);
    }

    /** @return array{Spec, string} */
    private function findContract(string $name, ?int $prefer): array
    {
        try {
            [$i, $id] = $this->index->resolveIn($name, 'contracts', $prefer);
        } catch (ConfigurationError $e) {
            throw new Failure($e->getMessage());
        }
        return [$this->index->spec($i), $id];
    }

    private function recorder(string $test, string $feature, string $contract): \Closure
    {
        return function (string $outcome = '') use ($test, $feature, $contract): void {
            $use = [$test, $feature, $contract, $outcome];
            $this->uses[implode("\0", $use)] = $use;
        };
    }

    /** @param array<string, mixed> $bindings "{spec index}\0{id}" => binding */
    public function addGenerated(array $rules, array $states, array $perf, array $authz): void
    {
        foreach ($this->index->specs as $i => $spec) {
            $feature = $spec->feature;
            foreach ($spec->section('rules') as $ruleId => $rule) {
                $ruleId = (string) $ruleId;
                $binding = $rules["{$i}\0{$ruleId}"] ?? null;
                foreach (array_keys($rule['decision_table']) as $r) {
                    $row = $r + 1;
                    $this->cases["{$feature}::{$ruleId}[{$row}]"] = [
                        'feature' => $i,
                        'keys' => [[$feature, 'rule', $ruleId]],
                        'body' => $binding === null ? null
                            : fn () => self::checkRuleRow($spec, $ruleId, $row, $binding),
                        'skip' => self::missingBinding('rule', $ruleId),
                    ];
                }
            }
            foreach ($spec->section('states') as $machine => $definition) {
                $machine = (string) $machine;
                $binding = $states["{$i}\0{$machine}"] ?? null;
                foreach (array_keys($definition['transitions']) as $source) {
                    $source = (string) $source;
                    $this->cases["{$feature}::{$machine}[{$source}]"] = [
                        'feature' => $i,
                        'keys' => [[$feature, 'state', $machine]],
                        'body' => $binding === null ? null
                            : fn () => self::checkState($binding, $machine, $definition['transitions'], $source),
                        'skip' => self::missingBinding('stateMachine', $machine),
                    ];
                }
            }
            foreach ($spec->section('performance') as $contract => $budget) {
                $contract = (string) $contract;
                $latency = isset($budget['p50_ms']) || isset($budget['p95_ms']) || isset($budget['p99_ms']);
                $binding = $perf["{$i}\0{$contract}"] ?? null;
                $runs = $this->perfRuns;
                $this->cases["{$feature}::{$contract}[performance]"] = [
                    'feature' => $i,
                    'keys' => [[$feature, 'performance', $contract]],
                    'body' => $binding === null || !$latency ? null
                        : fn () => self::checkPerformance($contract, $budget, $binding, $runs),
                    'skip' => $latency ? self::missingBinding('performance', $contract)
                        : 'throughput budgets need a load test; only latency is checked here',
                ];
            }
            foreach ($spec->roleContracts() as $contract) {
                $binding = $authz["{$i}\0{$contract}"] ?? null;
                foreach (array_keys($spec->authz()) as $role) {
                    $role = (string) $role;
                    $this->cases["{$feature}::{$contract}[as-{$role}]"] = [
                        'feature' => $i,
                        'keys' => [[$feature, 'authorization', $contract]],
                        'body' => $binding === null ? null
                            : fn (TestContext $context, Talk $talk) => self::checkAuthorization($spec, $contract, $role, $binding, $context, $talk),
                        'skip' => self::missingBinding('authorization', $contract),
                    ];
                }
            }
        }
    }

    /** A test registered with Runner::test(), run as a generated case. */
    public function addTest(string $name, array $ids, \Closure $fn): void
    {
        $body = static fn (TestContext $context) => $fn($context);
        $this->cases[$name] = ['body' => $body, 'skip' => null] + $this->resolveTest($ids);
    }

    /** A test run by PHPUnit itself (a method marked #[Spec]). */
    public function addMethod(string $name, array $ids): void
    {
        $this->methods[$name] = $this->resolveTest($ids);
    }

    /**
     * @param list<string> $ids
     * @return array{keys: list<array{string, string, string}>, requirements: list<string>, feature: ?int}
     */
    private function resolveTest(array $ids): array
    {
        $keys = [];
        $requirements = [];
        $feature = null;
        foreach ($ids as $id) {
            [$i, $item] = $this->index->resolve($id);
            $spec = $this->index->spec($i);
            $feature = $i;
            $kind = self::coverageKind($spec, $item);
            if ($kind !== null) {
                $keys[] = [$spec->feature, $kind, $item];
            }
            if (array_key_exists($item, $spec->section('requirements'))) {
                $requirements[] = "{$spec->feature}:{$item}";
            }
        }
        return [
            'keys' => $keys,
            'requirements' => $requirements,
            'feature' => $feature,
        ];
    }

    // --- coverage ----------------------------------------------------------------

    /**
     * The coverage of a run.
     *
     * @param array<string, Outcome> $outcomes test name => outcome
     * @param array<string, list<array{string, string, string}>> $extraCovers test name => keys, for tests not in $cases
     */
    public function report(array $outcomes, array $extraCovers, bool $testsFailed, bool $partial): Report
    {
        $covers = array_map(static fn (array $case) => $case['keys'], $this->cases) + $extraCovers;
        $passing = static fn (string $test) => isset($outcomes[$test]) && $outcomes[$test]->status === Outcome::PASSED;
        $uses = array_filter($this->uses, static fn (array $use) => $passing($use[0]));
        $lines = [];
        foreach ($this->coverageKeys() as $key) {
            $results = [];
            foreach ($uses as [, $feature, $contract, $outcome]) {
                if ($outcome !== '' && $key === [$feature, 'outcome', "{$contract}.{$outcome}"]) {
                    $results[] = Outcome::passed();
                }
            }
            foreach ($covers as $test => $keys) {
                if (in_array($key, $keys, true) && isset($outcomes[$test])) {
                    $results[] = $outcomes[$test];
                }
            }
            $failed = count(array_filter($results, static fn (Outcome $o) => $o->status === Outcome::FAILED));
            $passed = count(array_filter($results, static fn (Outcome $o) => $o->status === Outcome::PASSED));
            if ($failed > 0) {
                [$status, $detail] = ['failed', "{$failed} failing test(s)"];
            } elseif ($passed > 0 && ($unused = $this->unusedContract($key, $covers, $uses)) !== null) {
                [$status, $detail] = ['unproven', "no passing test of it used `{$unused}` through sdd"];
            } elseif ($passed > 0 && ($why = $this->whyUnproven($key, $covers, $passing)) !== null) {
                [$status, $detail] = ['unproven', $why];
            } elseif ($passed > 0) {
                [$status, $detail] = ['passed', count($results) . ' test(s)'];
            } elseif ($results !== [] && $results[0]->status === Outcome::SKIPPED) {
                [$status, $detail] = ['skipped', $results[0]->message];
            } else {
                [$status, $detail] = ['missing', self::hint($key)];
            }
            $lines[] = new CoverageLine($key[0], $this->label($key), $status, $detail);
        }
        $uncovered = (bool) array_filter($lines, static fn (CoverageLine $l) => $l->status !== 'passed');
        return new Report(
            $outcomes,
            $lines,
            array_map(static fn (Spec $s) => $s->feature, $this->index->specs),
            $testsFailed,
            $this->strict && !$partial && !$testsFailed && $uncovered,
            $this->strict && $partial,
        );
    }

    /**
     * The contract of a requirement when none of its passing tests used it.
     *
     * @param array{string, string, string} $key
     * @param array<string, list<array{string, string, string}>> $covers test name => keys
     * @param array<string, array{string, string, string, string}> $uses the uses by passing tests
     */
    private function unusedContract(array $key, array $covers, array $uses): ?string
    {
        [$feature, $kind, $name] = $key;
        if ($kind !== 'requirement') {
            return null;
        }
        $contract = $this->featureSpec($feature)->section('requirements')[$name]['contract'] ?? null;
        foreach ($uses as [$test, $usedIn, $used]) {
            if ($usedIn === $feature && $used === $contract && in_array($key, $covers[$test] ?? [], true)) {
                return null;
            }
        }
        return $contract;
    }

    /**
     * Why nobody knows that the declared side effects of a requirement are the real ones, or null.
     *
     * @param array{string, string, string} $key
     * @param array<string, list<array{string, string, string}>> $covers test name => keys
     * @param \Closure(string): bool $passing
     */
    private function whyUnproven(array $key, array $covers, \Closure $passing): ?string
    {
        [$feature, $kind, $name] = $key;
        if ($kind !== 'requirement'
            || !isset($this->featureSpec($feature)->section('requirements')[$name]['side_effects'])) {
            return null;
        }
        $why = 'no passing test of it used a contract';
        foreach ($covers as $test => $keys) {
            if (!$passing((string) $test) || !in_array($key, $keys, true)) {
                continue;
            }
            $shown = "{$test}\0{$feature}:{$name}";
            if (isset($this->proven[$shown])) {
                return null;
            }
            $why = $this->unproven[$shown] ?? $why;
        }
        return 'its side effects are not proven: ' . (Talk::notSeen() ?? $why);
    }

    private function featureSpec(string $feature): Spec
    {
        foreach ($this->index->specs as $spec) {
            if ($spec->feature === $feature) {
                return $spec;
            }
        }
        throw new \LogicException("unknown feature {$feature}");
    }

    /** @return list<array{string, string, string}> */
    private function coverageKeys(): array
    {
        $keys = [];
        foreach ($this->index->specs as $spec) {
            $f = $spec->feature;
            foreach (array_keys($spec->section('requirements')) as $name) {
                $keys[] = [$f, 'requirement', (string) $name];
            }
            foreach ($spec->section('contracts') as $name => $contract) {
                foreach ($contract['outcomes'] as $outcome) {
                    $keys[] = [$f, 'outcome', "{$name}.{$outcome}"];
                }
            }
            foreach (['rules' => 'rule', 'states' => 'state', 'performance' => 'performance'] as $section => $kind) {
                foreach (array_keys($spec->section($section)) as $name) {
                    $keys[] = [$f, $kind, (string) $name];
                }
            }
            foreach ($spec->roleContracts() as $name) {
                $keys[] = [$f, 'authorization', $name];
            }
        }
        return $keys;
    }

    private function label(array $key): string
    {
        [$feature, $kind, $name] = $key;
        $spec = $this->featureSpec($feature);
        return match ($kind) {
            'requirement' => "{$name} " . $spec->section('requirements')[$name]['title'],
            'outcome' => vsprintf('outcome %2$s of `%1$s`', explode('.', $name, 2)),
            'rule' => "{$name} " . $spec->section('rules')[$name]['title'],
            'state' => "state machine `{$name}`",
            'authorization' => "authorization for `{$name}`",
            default => "performance budget `{$name}`",
        };
    }

    private static function hint(array $key): string
    {
        [, $kind, $name] = $key;
        return match ($kind) {
            'requirement' => "no test marked #[Spec('{$name}')]",
            'outcome' => 'no passing test saw it',
            'rule' => self::missingBinding('rule', $name),
            'state' => self::missingBinding('stateMachine', $name),
            'authorization' => self::missingBinding('authorization', $name),
            default => self::missingBinding('performance', $name),
        };
    }

    public static function missingBinding(string $method, string $name): string
    {
        return "no binding: register one with ->{$method}('{$name}', ...)";
    }

    private static function coverageKind(Spec $spec, string $id): ?string
    {
        foreach (['requirements' => 'requirement', 'rules' => 'rule', 'states' => 'state'] as $section => $kind) {
            if (array_key_exists($id, $spec->section($section))) {
                return $kind;
            }
        }
        return null;
    }

    // --- checks ------------------------------------------------------------------

    private static function checkRuleRow(Spec $spec, string $ruleId, int $rowNumber, \Closure $fn): void
    {
        $rule = $spec->section('rules')[$ruleId];
        $row = $rule['decision_table'][$rowNumber - 1];
        $inputs = [];
        $shown = [];
        foreach ($rule['inputs'] as $name) {
            if (array_key_exists($name, $row)) {
                $inputs[$name] = $row[$name];
                $shown[] = "{$name}=" . Json::encode($row[$name]);
            }
        }
        $case = "{$ruleId} row {$rowNumber} (" . implode(', ', $shown) . ')';
        $expected = isset($row['error']) && is_string($row['error']) ? $row['error'] : null;
        try {
            $value = $fn(new Row($case, $inputs));
        } catch (\Throwable $error) {
            if (!ErrorCode::isDomainError($error)) {
                throw $error;
            }
            $code = ErrorCode::of($error);
            if ($expected !== null) {
                if ($spec->errorMatches($expected, $code)) {
                    return;
                }
                $got = $code !== null ? 'error code ' . Json::encode($code) : ErrorCode::describe($error);
                throw new Failure("{$case}: expected {$expected} ({$spec->errorCode($expected)}), got {$got}");
            }
            if ($code === null) {
                throw $error;
            }
            throw new Failure("{$case}: threw error {$code}: " . ErrorCode::describe($error));
        }
        $value = Json::toArray($value, "{$case} outputs");
        if ($expected !== null) {
            throw new Failure("{$case}: expected {$expected}, but it returned " . Json::encode($value));
        }
        if (!is_array($value) || ($value !== [] && array_is_list($value))) {
            throw new Failure("{$case}: the binding must return an array of outputs, got " . Json::encode($value));
        }
        $mismatches = [];
        foreach ($rule['outputs'] as $name) {
            if (!array_key_exists($name, $row)) {
                continue;
            }
            $want = $row[$name];
            if (!array_key_exists($name, $value)) {
                $mismatches[] = "{$name}: expected " . Json::encode($want) . ', got nothing';
            } elseif (!Json::equal($value[$name], $want)) {
                $mismatches[] = "{$name}: expected " . Json::encode($want) . ', got ' . Json::encode($value[$name]);
            }
        }
        if ($mismatches !== []) {
            throw new Failure("{$case}:\n  " . implode("\n  ", $mismatches));
        }
    }

    /** @param array<string, list<string>> $transitions */
    private static function checkState(StateMachine $machine, string $name, array $transitions, string $source): void
    {
        $state = $machine->stateOf($machine->start($source));
        if ($state !== $source) {
            throw new Failure("start('{$source}') returned an entity in state '{$state}'");
        }
        $allowed = $transitions[$source];
        $problems = [];
        foreach (array_keys($transitions) as $target) {
            $target = (string) $target;
            $entity = $machine->start($source);
            $isAllowed = in_array($target, $allowed, true);
            try {
                $machine->apply($entity, $target);
            } catch (\Throwable $error) {
                if (!ErrorCode::isDomainError($error)) {
                    throw $error;
                }
                if ($isAllowed) {
                    $problems[] = "{$source} -> {$target} is allowed but failed: " . ErrorCode::describe($error);
                } elseif (($state = $machine->stateOf($entity)) !== $source) {
                    $problems[] = "{$source} -> {$target} was refused but the state became '{$state}'";
                }
                continue;
            }
            if (!$isAllowed) {
                $problems[] = "{$source} -> {$target} is forbidden but was accepted";
            } elseif (($state = $machine->stateOf($entity)) !== $target) {
                $problems[] = "{$source} -> {$target} succeeded but the state is '{$state}'";
            }
        }
        if ($problems !== []) {
            throw new Failure("state machine `{$name}` from `{$source}`:\n  - " . implode("\n  - ", $problems));
        }
    }

    /** @param array<string, mixed> $budget */
    private static function checkPerformance(string $name, array $budget, \Closure $factory, int $runs): void
    {
        $fn = $factory();
        if (!is_callable($fn)) {
            throw new Failure("->performance('{$name}', ...): the factory must return the callable to time");
        }
        for ($i = 0; $i < min($runs, 3); $i++) {
            $fn();
        }
        $samples = [];
        for ($i = 0; $i < $runs; $i++) {
            $start = hrtime(true);
            $fn();
            $samples[] = (hrtime(true) - $start) / 1e6;
        }
        sort($samples);
        $problems = [];
        foreach (['p50' => 50, 'p95' => 95, 'p99' => 99] as $label => $p) {
            $limit = $budget["{$label}_ms"] ?? null;
            if ($limit === null) {
                continue;
            }
            $rank = (int) ceil(($p / 100) * count($samples));
            $got = $samples[max($rank - 1, 0)];
            if ($got > $limit) {
                $problems[] = sprintf('%s %.2f ms exceeds the budget of %s ms', $label, $got, Json::number($limit));
            }
        }
        if ($problems !== []) {
            throw new Failure("`{$name}` over {$runs} runs:\n  - " . implode("\n  - ", $problems));
        }
    }

    private static function checkAuthorization(
        Spec $spec,
        string $contract,
        string $role,
        \Closure $fn,
        TestContext $context,
        Talk $talk,
    ): void {
        $allowed = in_array($contract, $spec->authz()[$role] ?? [], true);
        $denied = $spec->deniedError();
        $denial = $denied !== null ? "{$denied} ({$spec->errorCode($denied)})" : 'an error';
        try {
            $result = $fn($role, $context);
            if ($result instanceof Answer && $result->exception !== null) {
                throw $result->exception;
            }
        } catch (\Throwable $error) {
            if (!ErrorCode::isDomainError($error)) {
                throw $error;
            }
            $code = ErrorCode::of($error);
            if ($denied !== null && !$spec->errorMatches($denied, $code)) {
                $what = $code !== null ? "error {$code} (" . ErrorCode::describe($error) . ')' : ErrorCode::describe($error);
                throw new Failure(
                    "calling `{$contract}` as `{$role}` threw {$what}, which is not a denial (expected {$denial} or success)",
                );
            }
            if ($allowed) {
                throw new Failure("role `{$role}` may call `{$contract}`, but was denied");
            }
            $talk->deny();
            if (Talk::notSeen() === null && !$talk->isUsed()) {
                throw new Failure("nobody saw what the refused call of `{$contract}` did: "
                    . 'the binding must use the contract through its $ctx');
            }
            return;
        }
        if (!$allowed) {
            throw new Failure("role `{$role}` may not call `{$contract}`, but the call succeeded (expected {$denial})");
        }
    }
}
