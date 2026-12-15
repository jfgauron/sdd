<?php

declare(strict_types=1);

namespace Sdd\Tests;

use PHPUnit\Framework\TestCase;

/** Runs PHPUnit on tests/fixtures/phpunit (a SpecTestCase + the extension) in a subprocess. */
final class PHPUnitIntegrationTest extends TestCase
{
    /** @return array{int, string} exit code, output */
    private static function phpunit(string $mode, string ...$args): array
    {
        $root = dirname(__DIR__);
        $command = array_merge(
            [PHP_BINARY, "{$root}/vendor/bin/phpunit", '-c', "{$root}/tests/fixtures/phpunit/phpunit.xml"],
            $args,
        );
        $env = getenv();
        $env['CALC_MODE'] = $mode;
        $process = proc_open($command, [1 => ['pipe', 'w'], 2 => ['redirect', 1]], $pipes, $root, $env);
        $output = stream_get_contents($pipes[1]);
        fclose($pipes[1]);
        return [proc_close($process), (string) $output];
    }

    public function testCompleteRunPassesAndPrintsCoverage(): void
    {
        [$code, $output] = self::phpunit('');
        self::assertSame(0, $code, $output);
        self::assertStringContainsString('calc: 5/5 spec items covered', $output);
        self::assertStringContainsString('OK (10 tests', $output);
    }

    public function testUncoveredRequirementFailsStrictRun(): void
    {
        [$code, $output] = self::phpunit('no-test');
        self::assertNotSame(0, $code, $output);
        self::assertStringContainsString('calc: 4/5 spec items covered', $output);
        self::assertStringContainsString('skipped  FR-001 Add numbers  (not written yet)', $output);
        self::assertStringContainsString('strict: some spec items are not covered by a passing test', $output);
    }

    public function testFilteredRunDoesNotEnforceStrict(): void
    {
        [$code, $output] = self::phpunit('no-test', '--filter', 'BR-001');
        self::assertSame(0, $code, $output);
        self::assertStringContainsString('strict not enforced: tests were filtered', $output);
    }

    public function testGeneratedTestsAreNamedAfterSpecItems(): void
    {
        [$code, $output] = self::phpunit('', '--testdox');
        self::assertSame(0, $code, $output);
        foreach (['calc::BR-001[4]', 'calc::door[open]', 'calc::add[performance]', 'calc::add[as-guest]'] as $name) {
            self::assertStringContainsString($name, $output);
        }
    }

    public function testFailingRequirementTestFailsTheRun(): void
    {
        [$code, $output] = self::phpunit('broken');
        self::assertNotSame(0, $code, $output);
        self::assertStringContainsString('failed   FR-001 Add numbers', $output);
        self::assertStringContainsString('Failed asserting that 3 is identical to 4.', $output);
        self::assertStringNotContainsString('checked after the test', $output);
    }

    public function testUnverifiedRequirementTestIsCheckedAfterwards(): void
    {
        [$code, $output] = self::phpunit('unverified');
        self::assertSame(0, $code, $output);
        self::assertStringContainsString('calc: 5/5 spec items covered', $output);

        [$code, $output] = self::phpunit('twice');
        self::assertNotSame(0, $code, $output);
        self::assertStringContainsString(
            "side effects do not match FR-001 (checked after the test, which did not call verify() or assertNone()):\n"
            . '  - event `Added`: expected 1, emitted 2',
            $output,
        );
        self::assertStringContainsString('failed   FR-001 Add numbers', $output);
    }

    public function testAssertNoneReplacesTheAutomaticCheck(): void
    {
        [$code, $output] = self::phpunit('assert-none');
        self::assertSame(0, $code, $output);
    }

    public function testUnknownIdFailsTheRun(): void
    {
        [$code, $output] = self::phpunit('unknown');
        self::assertNotSame(0, $code, $output);
        self::assertStringContainsString("->test('FR-042', 'nope'): unknown spec item 'FR-042'", $output);
    }
}
