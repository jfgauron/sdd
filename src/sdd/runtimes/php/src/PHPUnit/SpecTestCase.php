<?php

declare(strict_types=1);

namespace Sdd\PHPUnit;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\Attributes\PostCondition;
use PHPUnit\Framework\TestCase;
use Sdd\ConfigurationError;
use Sdd\ContractGuard;
use Sdd\Effects;
use Sdd\Runner;
use Sdd\Spec;
use Sdd\TestContext;

/**
 * Base class of a project's spec tests. `runner()` binds the specs to the code; every
 * generated test (decision-table rows, state machines, performance budgets, the
 * authorization matrix) runs as a data set of `testSpec`, e.g.
 * `testSpec with data set "greeting::BR-001[1]"`. Requirement tests are ordinary test
 * methods marked with what they verify: `#[Spec('FR-001')]`. A requirement test that
 * calls neither `->verify()` nor `->assertNone()` on `effects()` is verified automatically
 * when it passes, against each of its requirements that declares side effects.
 *
 * The coverage report and strict mode come from the extension registered in phpunit.xml:
 * `<extensions><bootstrap class="Sdd\PHPUnit\Extension"/></extensions>`.
 */
abstract class SpecTestCase extends TestCase
{
    private ?TestContext $sddContext = null;

    /** The specs and the bindings of the tests generated from them. */
    abstract protected static function runner(): Runner;

    /** @return array<string, array{string}> */
    final public static function sddCases(): array
    {
        $plan = self::sddPlan();
        $cases = [];
        foreach (array_keys($plan->cases) as $name) {
            $cases[(string) $name] = [(string) $name];
        }
        return $cases === [] ? ['(no generated tests)' => ['']] : $cases;
    }

    #[DataProvider('sddCases')]
    final public function testSpec(string $case): void
    {
        $plan = self::sddPlan();
        if (!isset($plan->cases[$case])) {
            $this->markTestSkipped('the specs have no rules, state machines, performance budgets or authorization');
        }
        $body = $plan->cases[$case]['body'];
        if ($body === null) {
            $this->markTestSkipped((string) $plan->cases[$case]['skip']);
        }
        $this->addToAssertionCount(1);
        $body();
    }

    /**
     * After a requirement test that passed without calling `verify()` or `assertNone()`:
     * check its side effects against each of its requirements that declares some.
     * (PHPUnit runs post-conditions only when the test itself passed.)
     */
    #[PostCondition]
    final public function sddVerifyEffects(): void
    {
        $method = self::sddPlan()->methods[$this->name()] ?? null;
        if ($method !== null) {
            $this->sddContext()->effects()->autoVerify($method['requirements']);
        }
    }

    /** The test's side-effect recorder; `->verify()` checks it against the test's requirement. */
    protected function effects(): Effects
    {
        return $this->sddContext()->effects();
    }

    /** A guard enforcing contract `$name` ("place_order" or "feature:place_order"). */
    protected function contract(string $name): ContractGuard
    {
        return $this->sddContext()->contract($name);
    }

    private function sddContext(): TestContext
    {
        if ($this->sddContext === null) {
            $plan = self::sddPlan();
            $this->sddContext = $plan->context($plan->methods[$this->name()] ?? null);
        }
        return $this->sddContext;
    }

    private static function sddPlan(): \Sdd\Plan
    {
        $class = static::class;
        if (isset(Session::$plans[$class])) {
            return Session::$plans[$class];
        }
        if (isset(Session::$errors[$class])) {
            throw new ConfigurationError(Session::$errors[$class]);
        }
        try {
            if (!Session::$extension) {
                throw new ConfigurationError(
                    'the sdd PHPUnit extension is not registered: add '
                    . '<extensions><bootstrap class="Sdd\PHPUnit\Extension"/></extensions> to phpunit.xml',
                );
            }
            $runner = static::runner();
            if (!$runner->hasRoot()) {
                $runner->root(self::projectRoot($class));
            }
            $methods = [];
            foreach ((new \ReflectionClass($class))->getMethods(\ReflectionMethod::IS_PUBLIC) as $method) {
                foreach ($method->getAttributes(Spec::class) as $attribute) {
                    $ids = $attribute->newInstance()->ids;
                    $methods[$method->getName()] = [...($methods[$method->getName()] ?? []), ...$ids];
                }
            }
            return Session::$plans[$class] = $runner->plan($methods);
        } catch (ConfigurationError $e) {
            Session::$errors[$class] = $e->getMessage();
            throw $e;
        }
    }

    /** The folder holding composer.json, above the test class's file. */
    private static function projectRoot(string $class): string
    {
        $file = (new \ReflectionClass($class))->getFileName();
        $dir = $file === false ? null : dirname($file);
        while ($dir !== null) {
            if (is_file($dir . '/composer.json')) {
                return $dir;
            }
            $parent = dirname($dir);
            $dir = $parent === $dir ? null : $parent;
        }
        return getcwd() ?: '.';
    }
}
