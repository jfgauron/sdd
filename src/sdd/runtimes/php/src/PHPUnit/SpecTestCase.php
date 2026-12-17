<?php

declare(strict_types=1);

namespace Sdd\PHPUnit;

use PHPUnit\Framework\Attributes\After;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\Attributes\PostCondition;
use PHPUnit\Framework\TestCase;
use Sdd\At;
use Sdd\ConfigurationError;
use Sdd\ContractGuard;
use Sdd\InterfaceGuard;
use Sdd\Runner;
use Sdd\Service;
use Sdd\Spec;
use Sdd\Talk;
use Sdd\TestContext;

/**
 * Base class of a project's spec tests. `runner()` binds the specs to the code; every
 * generated test (decision-table rows, state machines, performance budgets, the
 * authorization matrix) runs as a data set of `testSpec`, e.g.
 * `testSpec with data set "greeting::BR-001[1]"`. Requirement tests are ordinary test
 * methods marked with what they verify: `#[Spec('FR-001')]`. When one passes, sdd compares
 * what left the program with the `side_effects` of its requirements, and requires that each
 * answer of an interface was checked with `->expect()`.
 *
 * The coverage report and strict mode come from the extension registered in phpunit.xml:
 * `<extensions><bootstrap class="Sdd\PHPUnit\Extension"/></extensions>`.
 */
abstract class SpecTestCase extends TestCase
{
    private ?TestContext $sddContext = null;
    private ?Talk $sddTalk = null;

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
        if ($plan->cases[$case]['body'] === null) {
            $this->markTestSkipped((string) $plan->cases[$case]['skip']);
        }
        $this->addToAssertionCount(1);
        $plan->run($case);
    }

    /** After a test that passed, and after its other post-conditions: ask sdd what it saw. */
    #[PostCondition(PHP_INT_MIN)]
    final public function sddFinish(): void
    {
        if ($this->sddTalk !== null) {
            self::sddPlan()->finish($this->sddTalk);
        }
    }

    /** After each test, also one that failed: sdd must know that it ended. */
    #[After(PHP_INT_MIN)]
    final public function sddEnd(): void
    {
        $this->sddTalk?->abandon();
    }

    /** A guard enforcing contract `$name` ("place_order" or "feature:place_order"). */
    protected function contract(string $name): ContractGuard
    {
        return $this->sddContext()->contract($name);
    }

    /** A guard that uses a command, a server, an event or a file as its user does. */
    protected function interface(string $name, At $at = new At()): InterfaceGuard
    {
        return $this->sddContext()->interface($name, $at);
    }

    /** A service of tests/wiring.yaml: its address, what it answers and what it got. */
    protected function service(string $name): Service
    {
        return $this->sddContext()->service($name);
    }

    private function sddContext(): TestContext
    {
        if ($this->sddContext === null) {
            $plan = self::sddPlan();
            $dataSet = $this->dataName();
            $test = Session::testName($this->name(), $dataSet === '' ? null : $dataSet);
            $method = $plan->methods[$this->name()] ?? null;
            $this->sddTalk = $plan->talk($test, $method['requirements'] ?? []);
            $this->sddContext = new TestContext($plan, $this->sddTalk, $method['feature'] ?? null);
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
