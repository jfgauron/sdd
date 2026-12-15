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

    public static function record(string $class, string $method, int|string|null $dataSet, Outcome $outcome): void
    {
        $plan = self::$plans[$class] ?? null;
        if ($plan === null) {
            return;
        }
        if ($method === 'testSpec' && $dataSet !== null) {
            $name = (string) $dataSet;
        } elseif (isset($plan->methods[$method])) {
            $name = $dataSet === null ? $method : "{$method} with data set \"{$dataSet}\"";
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
