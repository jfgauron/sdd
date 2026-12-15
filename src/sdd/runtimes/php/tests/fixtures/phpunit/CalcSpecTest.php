<?php

declare(strict_types=1);

namespace Sdd\Tests\Fixtures;

use Sdd\Effects;
use Sdd\PHPUnit\SpecTestCase;
use Sdd\Runner;
use Sdd\Spec;
use Sdd\Tests\Calc;
use Sdd\Tests\Door;

/**
 * Env CALC_MODE: "" (complete), "no-test" (FR-001 test skips), "unknown" (bad ID),
 * "broken" (FR-001 fails, with an extra event), "unverified" (FR-001 does not call verify()),
 * "twice" (... and emits its event twice), "assert-none" (FR-001 calls assertNone() only).
 */
final class CalcSpecTest extends SpecTestCase
{
    protected static function runner(): Runner
    {
        $runner = Runner::new()
            ->specs(['tests/fixtures'])
            ->strict()
            ->perfRuns(5)
            ->rule('BR-001', [Calc::class, 'rule'])
            ->stateMachine('door', new Door())
            ->performance('add', fn () => fn () => Calc::add(1, 2))
            ->authorization('add', fn (string $role, Effects $effects) => Calc::add(1, 2, $effects, $role));
        if (getenv('CALC_MODE') === 'unknown') {
            $runner->test('FR-042', 'nope', fn () => null);
        }
        return $runner;
    }

    #[Spec('FR-001')]
    public function testAddNumbers(): void
    {
        if (getenv('CALC_MODE') === 'no-test') {
            $this->markTestSkipped('not written yet');
        }
        $mode = (string) getenv('CALC_MODE');
        if ($mode === 'assert-none') {
            $this->effects()->assertNone();
            return;
        }
        $events = $this->effects();
        $times = in_array($mode, ['twice', 'broken'], true) ? 2 : 1;
        for ($n = 0; $n < $times; $n++) {
            $sum = $this->contract('add')->call(['a' => 1, 'b' => 2], fn (array $i) => Calc::add($i['a'], $i['b'], $events));
        }
        self::assertSame($mode === 'broken' ? 4 : 3, $sum);
        if (!in_array($mode, ['unverified', 'twice'], true)) {
            $this->effects()->verify();
        }
    }
}
