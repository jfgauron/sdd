<?php

declare(strict_types=1);

namespace Sdd;

/**
 * Records a test's side effects. Hand the same instance to each test double:
 * `$effects->db('orders', 1)`, `$effects->event('OrderPlaced')`, ...
 */
final class Effects
{
    /** How the automatic check after a requirement test labels its failure. */
    public const AUTO_VERIFIED = 'checked after the test, which did not call verify() or assertNone()';

    /** @var list<array{string, int|string}> */
    private array $db = [];
    /** @var list<string> */
    private array $events = [];
    /** @var list<array{string, string}> */
    private array $calls = [];
    /** @var list<string> */
    private array $cacheWrites = [];
    /** @var list<string> */
    private array $cacheInvalidations = [];
    private bool $verified = false;

    /**
     * @param (\Closure(string): array{string, ?array<string, mixed>})|null $resolver
     *        requirement reference -> [id, side_effects]
     */
    public function __construct(
        private readonly ?\Closure $resolver = null,
        private readonly ?string $default = null,
    ) {
    }

    /** A change to a table/collection: a row delta (`1`, `-1`) or a word (`"updated"`). */
    public function db(string $table, int|string $change): void
    {
        $this->db[] = [$table, $change];
    }

    public function event(string $name): void
    {
        $this->events[] = $name;
    }

    public function call(string $service, string $operation): void
    {
        $this->calls[] = [$service, $operation];
    }

    public function cacheSet(string $key): void
    {
        $this->cacheWrites[] = $key;
    }

    public function cacheInvalidated(string $key): void
    {
        $this->cacheInvalidations[] = $key;
    }

    /** Forget everything recorded so far (call it after a test's setup). */
    public function clear(): void
    {
        $this->db = $this->events = $this->calls = $this->cacheWrites = $this->cacheInvalidations = [];
    }

    /**
     * Everything recorded so far.
     *
     * @return array{db: list<array{string, int|string}>, events: list<string>, calls: list<array{string, string}>, cache_writes: list<string>, cache_invalidations: list<string>}
     */
    public function recorded(): array
    {
        return [
            'db' => $this->db,
            'events' => $this->events,
            'calls' => $this->calls,
            'cache_writes' => $this->cacheWrites,
            'cache_invalidations' => $this->cacheInvalidations,
        ];
    }

    public function isEmpty(): bool
    {
        return self::compare([], $this->recorded()) === [];
    }

    /** Fail if anything at all was recorded. */
    public function assertNone(): void
    {
        $this->verified = true;
        $problems = self::compare([], $this->recorded());
        if ($problems !== []) {
            throw new Failure("expected no side effects:\n  - " . implode("\n  - ", $problems));
        }
        Assertions::passed();
    }

    /**
     * Check the recording against the side effects of the requirement the test is
     * registered for: everything declared happened, nothing undeclared happened.
     */
    public function verify(): void
    {
        $this->verified = true;
        if ($this->default === null) {
            throw new Failure(
                "verify() needs a requirement: mark the test with exactly one requirement, or call verifyFor('FR-001')",
            );
        }
        $this->verifyFor($this->default);
    }

    public function verifyFor(string $requirement): void
    {
        $this->verified = true;
        if ($this->resolver === null) {
            throw new Failure('this Effects is not attached to a spec; use $this->effects() in spec tests');
        }
        try {
            [$id, $expected] = ($this->resolver)($requirement);
        } catch (ConfigurationError $e) {
            throw new Failure($e->getMessage());
        }
        if ($expected === null) {
            throw new Failure(
                "{$id} does not specify side effects. Add side_effects to the spec (use {} if there must be none).",
            );
        }
        self::check($id, $expected, $this->recorded(), '');
        Assertions::passed();
    }

    /** Whether the test checked the recording: verify(), verifyFor() or assertNone() (clear() keeps it). */
    public function isVerified(): bool
    {
        return $this->verified;
    }

    /**
     * After a passing requirement test that called neither verify() nor assertNone(): check
     * the recording against each of `$requirements` (references, in order) that declares
     * side effects.
     *
     * @param list<string> $requirements
     */
    public function autoVerify(array $requirements): void
    {
        if ($this->verified || $this->resolver === null) {
            return;
        }
        foreach ($requirements as $requirement) {
            [$id, $expected] = ($this->resolver)($requirement);
            if ($expected !== null) {
                self::check($id, $expected, $this->recorded(), ' (' . self::AUTO_VERIFIED . ')');
            }
        }
    }

    /**
     * @param array<string, mixed> $expected
     * @param array<string, list<mixed>> $recorded
     */
    private static function check(string $id, array $expected, array $recorded, string $note): void
    {
        $problems = self::compare($expected, $recorded);
        if ($problems !== []) {
            throw new Failure("side effects do not match {$id}{$note}:\n  - " . implode("\n  - ", $problems));
        }
    }

    /** `"cart:{customer_id}"` matches `"cart:42"`. */
    private static function keyPattern(string $key): string
    {
        $parts = preg_split('/\{[^{}]+\}/', $key);
        $parts = array_map(static fn (string $p): string => preg_quote($p, '/'), $parts);
        return '/^' . implode('.+?', $parts) . '$/s';
    }

    /** @param list<string> $list */
    private static function uniqueSorted(array $list): array
    {
        $list = array_values(array_unique($list));
        sort($list, SORT_STRING);
        return $list;
    }

    /**
     * Problems found comparing a recording with declared side effects (empty if they match).
     *
     * @param array<string, mixed> $expected a requirement's `side_effects`
     * @param array<string, list<mixed>> $recorded see recorded()
     * @return list<string>
     */
    public static function compare(array $expected, array $recorded): array
    {
        $problems = [];

        $byTable = [];
        foreach ($recorded['db'] as [$table, $change]) {
            $byTable[$table][] = $change;
        }
        foreach ($expected['db'] ?? [] as $table => $want) {
            $table = (string) $table;
            if (!array_key_exists($table, $byTable)) {
                $shown = is_string($want) ? $want : Json::encode($want);
                $problems[] = "expected a change to `{$table}` ({$shown}), none recorded";
                continue;
            }
            $got = $byTable[$table];
            unset($byTable[$table]);
            if (is_int($want)) {
                $delta = array_sum(array_map(static fn ($c) => is_int($c) ? $c : 0, $got));
                if ($delta !== $want) {
                    $problems[] = sprintf('`%s`: expected %+d rows, recorded %+d', $table, $want, $delta);
                }
            }
        }
        foreach ($byTable as $table => $got) {
            $problems[] = "undeclared change to `{$table}`: " . implode(', ', array_map('strval', $got));
        }

        $emitted = array_count_values($recorded['events']);
        $declaredEvents = [];
        foreach ($expected['events'] ?? [] as $event) {
            $name = (string) $event['name'];
            $count = $event['count'] ?? null;
            $declaredEvents[$name] = true;
            $got = $emitted[$name] ?? 0;
            if ($got === 0) {
                $problems[] = "expected event `{$name}`, not emitted";
            } elseif ($count !== null && $got !== $count) {
                $problems[] = "event `{$name}`: expected {$count}, emitted {$got}";
            }
        }
        $undeclared = array_filter(
            $recorded['events'],
            static fn ($e) => !isset($declaredEvents[$e]),
        );
        foreach (self::uniqueSorted($undeclared) as $name) {
            $problems[] = "undeclared event `{$name}`";
        }

        $made = [];
        foreach ($recorded['calls'] as [$service, $operation]) {
            $key = "{$service}\0{$operation}";
            $made[$key] = ($made[$key] ?? 0) + 1;
        }
        $declaredCalls = [];
        foreach ($expected['external_calls'] ?? [] as $call) {
            $declaredCalls["{$call['service']}\0{$call['operation']}"] = $call['count'] ?? null;
        }
        ksort($declaredCalls, SORT_STRING);
        foreach ($declaredCalls as $key => $count) {
            $call = str_replace("\0", '.', (string) $key);
            $got = $made[$key] ?? 0;
            if ($got === 0) {
                $problems[] = "expected external call `{$call}`, not made";
            } elseif ($count !== null && $got !== $count) {
                $problems[] = "external call `{$call}`: expected {$count}, made {$got}";
            }
        }
        $undeclaredCalls = array_keys(array_diff_key($made, $declaredCalls));
        $undeclaredCalls = array_map('strval', $undeclaredCalls);
        sort($undeclaredCalls, SORT_STRING);
        foreach ($undeclaredCalls as $key) {
            $problems[] = 'undeclared external call `' . str_replace("\0", '.', $key) . '`';
        }

        $caches = [
            ['cache write', $expected['cache_set'] ?? [], $recorded['cache_writes']],
            ['cache invalidation', $expected['cache_invalidated'] ?? [], $recorded['cache_invalidations']],
        ];
        foreach ($caches as [$label, $keys, $got]) {
            $patterns = [];
            foreach ($keys as $key) {
                $patterns[$key] = self::keyPattern($key);
            }
            foreach ($patterns as $key => $pattern) {
                if (!array_filter($got, static fn ($g) => preg_match($pattern, $g) === 1)) {
                    $problems[] = "expected {$label} `{$key}`, none recorded";
                }
            }
            foreach ($got as $key) {
                if (!array_filter($patterns, static fn ($p) => preg_match($p, $key) === 1)) {
                    $problems[] = "undeclared {$label} `{$key}`";
                }
            }
        }

        return $problems;
    }
}
