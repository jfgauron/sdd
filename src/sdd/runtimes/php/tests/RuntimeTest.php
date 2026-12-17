<?php

declare(strict_types=1);

namespace Sdd\Tests;

use PHPUnit\Framework\TestCase;
use Sdd\ConfigurationError;
use Sdd\Outcome;
use Sdd\Report;
use Sdd\Runner;
use Sdd\TestContext;

/**
 * End-to-end tests of the runner on tests/fixtures/calc.spec.yaml (read through
 * `sdd export`, so the sdd CLI must be installed). Run them with `sdd test -- vendor/bin/phpunit`.
 */
final class RuntimeTest extends TestCase
{
    private static function base(): Runner
    {
        return Runner::new()
            ->root(dirname(__DIR__))
            ->specs(['tests/fixtures/calc.spec.yaml'])
            ->strict()
            ->perfRuns(5);
    }

    private static function withRule(Runner $r): Runner
    {
        return $r->rule('BR-001', [Calc::class, 'rule']);
    }

    private static function withDoor(Runner $r): Runner
    {
        return $r->stateMachine('door', new Door());
    }

    private static function withPerf(Runner $r): Runner
    {
        return $r->performance('add', fn () => fn () => Calc::add(1, 2));
    }

    private static function withAuthz(Runner $r): Runner
    {
        return $r->authorization('add', fn (string $role, TestContext $ctx) => Calc::inDirectory(
            $ctx,
            fn (string $directory) => Calc::add(1, 2, $directory, $role),
        ));
    }

    private static function withTest(Runner $r): Runner
    {
        return $r->test('FR-001', 'add_numbers', function (TestContext $ctx): void {
            self::assertSame(3, Calc::inDirectory($ctx, fn (string $directory) => Calc::add(1, 2, $directory)));
        });
    }

    private static function complete(): Runner
    {
        return self::withTest(self::withAuthz(self::withPerf(self::withDoor(self::withRule(self::base())))));
    }

    /** Everything but the FR-001 test. */
    private static function untested(): Runner
    {
        return self::withAuthz(self::withPerf(self::withDoor(self::withRule(self::base()))));
    }

    private static function failure(Report $report, string $test): string
    {
        $outcome = $report->outcome($test);
        self::assertNotNull($outcome, "no outcome for {$test}");
        self::assertSame(Outcome::FAILED, $outcome->status, "expected {$test} to fail: " . print_r($outcome, true));
        return $outcome->message;
    }

    private static function configurationError(Runner $runner): string
    {
        try {
            $runner->execute();
        } catch (ConfigurationError $e) {
            return $e->getMessage();
        }
        self::fail('expected a configuration error');
    }

    public function testEverythingPassesAndIsCovered(): void
    {
        $report = self::complete()->execute();
        self::assertFalse($report->testsFailed, print_r($report->outcomes, true));
        self::assertFalse($report->strictFailed);
        self::assertCount(5, $report->coverage);
        foreach ($report->coverage as $line) {
            self::assertSame('passed', $line->status, print_r($line, true));
        }
        // 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
        self::assertCount(10, $report->outcomes);
        self::assertArrayHasKey('calc::BR-001[1]', $report->outcomes);
        self::assertArrayHasKey('calc::door[closed]', $report->outcomes);
        self::assertArrayHasKey('calc::add[performance]', $report->outcomes);
        self::assertArrayHasKey('calc::add[as-guest]', $report->outcomes);
        self::assertStringContainsString('calc: 5/5 spec items covered', $report->render());
    }

    public function testWrongRuleOutputIsReported(): void
    {
        $runner = self::withTest(self::withAuthz(self::withPerf(self::withDoor(self::base()))))
            ->rule('BR-001', function ($row) {
                $n = $row->get('n');
                return ['sign' => $n === 0 ? 'positive' : Calc::sign($n)];
            });
        $message = self::failure($runner->execute(), 'calc::BR-001[2]');
        self::assertStringContainsString('BR-001 row 2 (n=0)', $message);
        self::assertStringContainsString('sign: expected "zero", got "positive"', $message);
    }

    public function testRuleRowExpectingAnError(): void
    {
        $runner = self::withTest(self::withAuthz(self::withPerf(self::withDoor(self::base()))))
            ->rule('BR-001', fn ($row) => ['sign' => 'positive']);
        $message = self::failure($runner->execute(), 'calc::BR-001[4]');
        self::assertStringContainsString('expected ERR-001, but it returned', $message);
    }

    public function testForbiddenTransitionAcceptedFails(): void
    {
        $runner = self::withTest(self::withAuthz(self::withPerf(self::withRule(self::base()))))
            ->stateMachine('door', new Door(allowSame: true));
        $message = self::failure($runner->execute(), 'calc::door[closed]');
        self::assertStringContainsString('closed -> closed is forbidden but was accepted', $message);
    }

    public function testUndeclaredSideEffectFails(): void
    {
        $runner = self::untested()->test('FR-001', 'add', fn (TestContext $ctx) => Calc::inDirectory(
            $ctx,
            function (string $directory): int {
                file_put_contents("{$directory}/oops", 'x');
                return Calc::add(1, 2, $directory);
            },
        ));
        self::assertSame(
            "side effects do not match FR-001:\n  - undeclared created file `oops`",
            self::failure($runner->execute(), 'add'),
        );
    }

    public function testASideEffectThatDoesNotHappenFails(): void
    {
        $runner = self::untested()->test('FR-001', 'add', fn (TestContext $ctx) => Calc::inDirectory($ctx, fn () => 3));
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString('expected created file `added.log`, none', $message);
    }

    public function testWithoutASessionSideEffectsAreUnproven(): void
    {
        $session = getenv('SDD_SESSION');
        putenv('SDD_SESSION');
        try {
            $report = self::complete()->execute();
        } finally {
            putenv("SDD_SESSION={$session}");
        }
        self::assertFalse($report->testsFailed, print_r($report->outcomes, true));
        self::assertTrue($report->strictFailed);
        self::assertSame('unproven', $report->coverage[0]->status);
        self::assertStringContainsString('`sdd test`', $report->coverage[0]->detail);
    }

    public function testAProblemThatTheTestCatchesFails(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            try {
                $ctx->service('printer')->address();
            } catch (\Throwable) {
            }
            Calc::inDirectory($ctx, fn (string $directory) => Calc::add(1, 2, $directory));
        });
        self::assertStringContainsString('printer', self::failure($runner->execute(), 'add'));
    }

    public function testADeclaredErrorFailsTheTest(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            $ctx->contract('add')->call(['a' => 1000, 'b' => 2], fn (array $i) => Calc::add($i['a'], $i['b']));
        });
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString('`add` failed with ERR-001 (TOO_BIG): ', $message);
    }

    public function testContractInputIsValidated(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            $ctx->contract('add')->call(['a' => 1, 'b' => '2'], fn () => 3);
        });
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString('add input violates its schema', $message);
        self::assertStringContainsString('b:', $message);
    }

    public function testContractOutputIsValidated(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            $ctx->contract('add')->call(['a' => 1, 'b' => 2], fn () => 'three');
        });
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString('add output violates its schema', $message);
    }

    public function testUndeclaredErrorFails(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            $ctx->contract('add')->call(['a' => 1, 'b' => 2], fn () => throw new CalcError('UNUSED'));
        });
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString('which the contract does not declare in raises', $message);
    }

    public function testErrorOutsideTheCatalogFails(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            $ctx->contract('add')->call(['a' => 1, 'b' => 2], fn () => throw new CalcError('NOPE'));
        });
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString("which is not in the spec's error catalog", $message);
    }

    public function testExpectedErrorHelper(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            $guard = $ctx->contract('add');
            $add = fn (array $i) => Calc::add($i['a'], $i['b']);
            $guard->expectError('ERR-001', ['a' => 1000, 'b' => 1], $add);
            $guard->expectError('ERR-001', ['a' => 1, 'b' => 1], $add);
        });
        $message = self::failure($runner->execute(), 'add');
        self::assertStringContainsString('expected ERR-001 (TOO_BIG), but `add` succeeded', $message);
    }

    public function testForbiddenRoleThatGetsThroughFails(): void
    {
        $runner = self::withTest(self::withPerf(self::withDoor(self::withRule(self::base()))))
            ->authorization('add', fn (string $role, TestContext $ctx) => Calc::inDirectory(
                $ctx,
                fn (string $directory) => Calc::add(1, 2, $directory),
            ));
        $message = self::failure($runner->execute(), 'calc::add[as-guest]');
        self::assertStringContainsString(
            'role `guest` may not call `add`, but the call succeeded (expected ERR-003 (FORBIDDEN))',
            $message,
        );
    }

    public function testRefusedCallWithSideEffectsFails(): void
    {
        $runner = self::withTest(self::withPerf(self::withDoor(self::withRule(self::base()))))
            ->authorization('add', fn (string $role, TestContext $ctx) => Calc::inDirectory(
                $ctx,
                function (string $directory) use ($role): int {
                    file_put_contents("{$directory}/audit", 'x');
                    return Calc::add(1, 2, $directory, $role);
                },
            ));
        $message = self::failure($runner->execute(), 'calc::add[as-guest]');
        self::assertStringContainsString('refused call had side effects', $message);
        self::assertStringContainsString('undeclared created file `audit`', $message);
    }

    public function testRefusedCallThatNobodySawFails(): void
    {
        $runner = self::withTest(self::withPerf(self::withDoor(self::withRule(self::base()))))
            ->authorization('add', fn (string $role) => Calc::add(1, 2, null, $role));
        $message = self::failure($runner->execute(), 'calc::add[as-guest]');
        self::assertStringContainsString('nobody saw what the refused call of `add` did', $message);
    }

    public function testUnknownTestIdIsAConfigurationError(): void
    {
        $error = self::configurationError(self::base()->test('FR-042', 'nope', fn () => null));
        self::assertStringContainsString("unknown spec item 'FR-042'", $error);
    }

    public function testBindingForUnknownRuleIsAConfigurationError(): void
    {
        $error = self::configurationError(self::base()->rule('BR-009', fn () => []));
        self::assertStringContainsString("->rule('BR-009')", $error);
    }

    public function testMissingRequirementTestFailsStrictMode(): void
    {
        $report = self::untested()->execute();
        self::assertFalse($report->testsFailed);
        self::assertTrue($report->strictFailed);
        $lines = array_values(array_filter($report->coverage, fn ($l) => str_starts_with($l->item, 'FR-001')));
        self::assertSame('missing', $lines[0]->status);
        self::assertStringContainsString('calc: 4/5 spec items covered', $report->render());
    }

    public function testStrictModeIsNotEnforcedOnFilteredRuns(): void
    {
        $report = self::untested()->execute('BR-001');
        self::assertFalse($report->strictFailed);
        self::assertStringContainsString('strict not enforced: tests were filtered', $report->render());
    }

    public function testMissingBindingIsSkippedAndReported(): void
    {
        $report = self::withTest(self::withAuthz(self::withPerf(self::withRule(self::base()))))->execute();
        self::assertSame(Outcome::SKIPPED, $report->outcome('calc::door[open]')?->status);
        $lines = array_values(array_filter($report->coverage, fn ($l) => $l->item === 'state machine `door`'));
        self::assertSame('skipped', $lines[0]->status);
        self::assertStringContainsString("->stateMachine('door', ...)", $lines[0]->detail);
        self::assertTrue($report->strictFailed);
    }

    public function testUnsupportedIrVersionIsRejected(): void
    {
        $this->expectException(ConfigurationError::class);
        $this->expectExceptionMessage('spec document version 1 is not supported (expected 4)');
        Runner::new()->withIrJson('{"sdd_ir": 1, "specs": []}');
    }

    public function testFailingTestKeepsItsOwnMessage(): void
    {
        $runner = self::untested()->test('FR-001', 'add', function (TestContext $ctx): void {
            Calc::inDirectory($ctx, fn () => 3);
            self::fail('wrong sum');
        });
        self::assertSame('wrong sum', self::failure($runner->execute(), 'add'));
    }
}
