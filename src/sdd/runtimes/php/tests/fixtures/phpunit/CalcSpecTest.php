<?php

declare(strict_types=1);

namespace Sdd\Tests\Fixtures;

use Sdd\PHPUnit\SpecTestCase;
use Sdd\Runner;
use Sdd\Spec;
use Sdd\TestContext;
use Sdd\Tests\Calc;
use Sdd\Tests\Door;
use Sdd\Tests\TemporaryDirectory;

/**
 * Env CALC_MODE: "" (complete), "no-test" (FR-001 test skips), "unknown" (bad ID), "broken"
 * (FR-001 fails, and writes another file), "undeclared" (FR-001 writes another file), "caught"
 * (FR-001 catches a problem of sdd).
 */
final class CalcSpecTest extends SpecTestCase
{
    protected static function runner(): Runner
    {
        $runner = Runner::new()
            ->specs(['tests/fixtures/calc.spec.yaml'])
            ->strict()
            ->perfRuns(5)
            ->rule('BR-001', [Calc::class, 'rule'])
            ->stateMachine('door', new Door())
            ->performance('add', fn () => fn () => Calc::add(1, 2))
            ->authorization('add', fn (string $role, TestContext $ctx) => Calc::inDirectory(
                $ctx,
                fn (string $directory) => Calc::add(1, 2, $directory, $role),
            ));
        if (getenv('CALC_MODE') === 'unknown') {
            $runner->test('FR-042', 'nope', fn () => null);
        }
        return $runner;
    }

    #[Spec('FR-001')]
    public function testAddNumbers(): void
    {
        $mode = (string) getenv('CALC_MODE');
        if ($mode === 'no-test') {
            $this->markTestSkipped('not written yet');
        }
        if ($mode === 'caught') {
            try {
                $this->service('printer')->address();
            } catch (\Throwable) {
            }
        }
        $sum = TemporaryDirectory::use(fn (string $directory) => $this->contract('add')->in($directory)->call(
            ['a' => 1, 'b' => 2],
            function (array $input) use ($directory, $mode): int {
                if ($mode === 'broken' || $mode === 'undeclared') {
                    file_put_contents("{$directory}/oops", 'x');
                }
                return Calc::add($input['a'], $input['b'], $directory);
            },
        ));
        self::assertSame($mode === 'broken' ? 4 : 3, $sum);
    }
}
