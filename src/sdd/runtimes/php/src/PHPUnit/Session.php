<?php

declare(strict_types=1);

namespace Sdd\PHPUnit;

use Sdd\Outcome;
use Sdd\Plan;

/** The state of one PHPUnit run, shared by SpecTestCase and the Extension. */
final class Session
{
    public static bool $extension = false;
    public static bool $partial = false;

    /** @var array<class-string, Plan> */
    public static array $plans = [];
    /** @var array<class-string, string> */
    public static array $errors = [];
    /** @var array<class-string, array<string, Outcome>> */
    public static array $outcomes = [];
    /** @var array<class-string, array<string, list<array{string, string, string}>>> */
    public static array $covers = [];

    /** What this process knows, for the process that makes the report (see ParaTest). */
    public static function export(): string
    {
        $shown = array_map(static fn (Plan $plan) => $plan->shown(), self::$plans);
        return serialize([self::$errors, self::$outcomes, self::$covers, $shown]);
    }

    public static function import(string $exported): void
    {
        [$errors, $outcomes, $covers, $shown] = unserialize($exported, ['allowed_classes' => [Outcome::class]]);
        self::$errors += $errors;
        foreach ($outcomes as $class => $found) {
            self::$outcomes[$class] = $found + (self::$outcomes[$class] ?? []);
        }
        foreach ($covers as $class => $found) {
            self::$covers[$class] = $found + (self::$covers[$class] ?? []);
        }
        foreach ($shown as $class => $found) {
            (self::$plans[$class] ?? null)?->addShown($found);
        }
    }

    /** The name of a requirement test in the outcomes. */
    public static function testName(string $method, int|string|null $dataSet): string
    {
        return $dataSet === null ? $method : "{$method} with data set \"{$dataSet}\"";
    }

    public static function record(string $class, string $method, int|string|null $dataSet, Outcome $outcome): void
    {
        $plan = self::$plans[$class] ?? null;
        if ($plan === null) {
            return;
        }
        if ($method === 'testSpec' && $dataSet !== null) {
            $name = (string) $dataSet;
        } elseif (isset($plan->methods[$method])) {
            $name = self::testName($method, $dataSet);
            self::$covers[$class][$name] = $plan->methods[$method]['keys'];
        } else {
            return;
        }
        $previous = self::$outcomes[$class][$name] ?? null;
        if ($previous === null || $previous->status === Outcome::PASSED) {
            self::$outcomes[$class][$name] = $outcome;
        }
    }
}
