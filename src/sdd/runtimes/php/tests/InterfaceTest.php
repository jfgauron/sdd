<?php

declare(strict_types=1);

namespace Sdd\Tests;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;
use Sdd\Answer;
use Sdd\At;
use Sdd\Delivery;
use Sdd\Outcome;
use Sdd\Row;
use Sdd\Runner;
use Sdd\TestContext;

/** The interface guard on tests/fixtures/interfaces: a command, an event and a file. */
final class InterfaceTest extends TestCase
{
    /** @param array<string, ?string> $environment */
    private static function here(array $environment = []): At
    {
        return new At(directory: 'tests/fixtures/interfaces', environment: $environment);
    }

    private static function tool(): Runner
    {
        return Runner::new()->root(dirname(__DIR__))->specs(['tests/fixtures/interfaces'])->strict();
    }

    private static function withRoles(): Runner
    {
        return self::tool()->authorization(
            'greet',
            fn (string $role, TestContext $ctx): Answer => $ctx->interface('greet', self::here(['ROLE' => $role]))
                ->use(['name' => 'Ada']),
        );
    }

    private static function withGreetings(Runner $runner): Runner
    {
        return $runner->rule('BR-001', function (Row $row) use ($runner): array {
            $seen = $runner->context()->interface('greet', self::here())->use(['name' => $row->get('name')])->expect(0);
            return ['printed' => trim($seen->observation['stdout'])];
        });
    }

    private static function greets(TestContext $ctx): void
    {
        $greet = $ctx->interface('greet', self::here());
        $seen = $greet->use(['name' => 'Ada', 'environment' => ['GREETING' => 'Hi']])->expect(0);
        self::assertSame("Hi, Ada!\n", $seen->observation['stdout']);
        self::assertNull($seen->exception);
        self::assertSame('BAD_WORD', $greet->use(['name' => 'bad'])->expect('ERR-001')->exception?->errorCode());
        $greet->use()->expect(2);
    }

    /** Keep a log, in the new directory that sdd makes for the test. */
    private static function logs(string $log): \Closure
    {
        return fn (TestContext $ctx) => $ctx->interface('greet')
            ->use(['name' => 'Ada', 'environment' => ['LOG' => $log]])->expect(0);
    }

    private static function takesWords(TestContext $ctx, string $dir): void
    {
        $said = $ctx->interface('word_said', new At(directory: $dir))->receive(function (Delivery $delivery) use ($dir): void {
            $word = $delivery->payload['word'];
            if (!is_string($word) || $word === 'bad') {
                throw new CalcError('BAD_WORD');
            }
            file_put_contents("{$dir}/words.json", json_encode([$word]));
        });
        $said->use(['payload' => ['word' => 'hi']])->expect('accepted');
        $said->use(['payload' => ['word' => 'bad']])->expect('ERR-001');
        $said->use(['payload' => ['word' => 3]])->expect('ERR-001');
        $ctx->interface('word_list', new At(directory: $dir))->use()->expect('written');
    }

    public function testInterfacesAreUsedAndCovered(): void
    {
        $report = self::withGreetings(self::withRoles())
            ->test('FR-001', 'greets', self::greets(...))
            ->test('FR-002', 'takes_words', fn (TestContext $ctx) => TemporaryDirectory::use(
                fn (string $dir) => self::takesWords($ctx, $dir),
            ))
            ->test('FR-003', 'logs', self::logs('1'))
            ->execute();
        self::assertFalse($report->testsFailed, print_r($report->outcomes, true));
        self::assertCount(11, $report->coverage);
        self::assertFalse($report->strictFailed, $report->render());
    }

    public function testOutcomesThatNoPassingTestSawAreMissing(): void
    {
        $report = self::withRoles()
            ->test('FR-001', 'around', fn () => null)
            ->test('FR-002', 'fails', fn (TestContext $ctx) => $ctx->interface('greet', self::here())->use()->expect(0))
            ->execute();
        self::assertStringContainsString('`greet`: expected 0, got outcome 2: {', (string) $report->outcome('fails')?->message);
        $lines = [];
        foreach ($report->coverage as $line) {
            $lines[$line->item] = [$line->status, $line->detail];
        }
        self::assertSame(['unproven', 'no passing test of it used `greet` through sdd'], $lines['FR-001 Greet someone']);
        self::assertSame(['missing', 'no passing test saw it'], $lines['outcome 2 of `greet`']);
        self::assertSame(['passed', '1 test(s)'], $lines['outcome 0 of `greet`']);
    }

    public function testAnAuthorizationBindingCanThrowTheError(): void
    {
        $runner = self::tool()->authorization('greet', function (string $role, TestContext $ctx): void {
            $seen = $ctx->interface('greet', self::here(['ROLE' => $role]))->use(['name' => 'Ada']);
            if ($seen->exception !== null) {
                throw $seen->exception;
            }
        });
        $report = $runner->execute();
        self::assertSame(Outcome::PASSED, $report->outcome('tool::greet[as-user]')?->status);
        self::assertSame(Outcome::PASSED, $report->outcome('tool::greet[as-guest]')?->status);
    }

    /** @return array<string, array{\Closure, string}> */
    public static function broken(): array
    {
        return [
            'undeclared outcome' => [
                fn (TestContext $ctx) => $ctx->interface('greet', self::here())->use(['name' => 'crash']),
                'gave the outcome 3, which the contract does not declare',
            ],
            'not as declared' => [
                fn (TestContext $ctx) => $ctx->interface('greet', self::here())
                    ->use(['name' => 'Ada', 'environment' => ['GREETING' => 'hi']]),
                'stdout does not match',
            ],
            'as a function' => [fn (TestContext $ctx) => $ctx->contract('greet'), 'is a cli interface'],
            'no receiver' => [fn (TestContext $ctx) => $ctx->interface('word_said')->use(), '->receive()'],
            'an error without a code' => [
                fn (TestContext $ctx) => $ctx->interface('word_said')
                    ->receive(fn () => throw new \RuntimeException('oops'))->use(['payload' => ['word' => 'hi']]),
                'failed with an error that has no code: RuntimeException: oops',
            ],
        ];
    }

    #[DataProvider('broken')]
    public function testInterfacesThatBreakTheirContract(\Closure $test, string $told): void
    {
        $report = self::tool()->test('FR-001', 'broken', $test)->execute();
        self::assertSame(Outcome::FAILED, $report->outcome('broken')?->status);
        self::assertStringContainsString($told, (string) $report->outcome('broken')?->message);
    }

    /** @return array<string, array{\Closure, string}> */
    public static function brokenUses(): array
    {
        return array_diff_key(self::broken(), ['as a function' => true]);
    }

    #[DataProvider('brokenUses')]
    public function testAProblemThatTheTestCatchesFails(\Closure $test, string $told): void
    {
        $this->testInterfacesThatBreakTheirContract(function (TestContext $ctx) use ($test): void {
            try {
                $test($ctx);
            } catch (\Throwable) {
            }
        }, $told);
    }

    /**
     * A runner on a spec with one contract, `go`.
     *
     * @param array<string, mixed> $contract
     * @param array<string, mixed> $rest
     */
    private static function document(array $contract, array $rest): Runner
    {
        $go = $contract + ['kind' => 'cli', 'mode' => 'exchange', 'outcomes' => [], 'raises' => [], 'input' => new \stdClass()];
        $spec = $rest + ['feature' => 'x', 'title' => 'X', 'contracts' => ['go' => $go]];
        return Runner::new()->withIrJson((string) json_encode(['sdd_ir' => 4, 'specs' => [['source' => 'x', 'spec' => $spec]]]));
    }

    public function testAFailureOfTheGuardIsNotADenial(): void
    {
        $runner = self::document(['roles' => true], ['security' => ['authz' => ['guest' => []], 'denied_error' => null]]);
        $runner->authorization('go', fn (string $role, TestContext $ctx) => $ctx->interface('go')->receive(fn () => null)->use());
        self::assertSame(Outcome::FAILED, $runner->execute()->outcome('x::go[as-guest]')?->status);
    }

    public function testARefusedCallThatChangesAFileFails(): void
    {
        $runner = self::tool()->authorization('greet', function (string $role, TestContext $ctx): Answer {
            // The program refuses "late" after it kept the log.
            $input = $role === 'guest' ? ['name' => 'late', 'environment' => ['LOG' => '1']] : ['name' => 'Ada'];
            return $ctx->interface('greet')->use($input);
        });
        self::assertStringContainsString(
            "the refused call had side effects:\n  - undeclared created file `log/late.txt`",
            (string) $runner->execute()->outcome('tool::greet[as-guest]')?->message,
        );
    }

    public function testSideEffectsOfAnInterface(): void
    {
        foreach ([
            'expected created file `log/*.txt`, none' => self::logs(''),
            '`greet` was used, but its outcome was never checked: add ->expect(...)'
                => fn (TestContext $ctx) => $ctx->interface('greet')->use(['name' => 'Ada']),
        ] as $told => $test) {
            $report = self::withRoles()->test('FR-003', 'logs', $test)->execute();
            self::assertStringContainsString($told, (string) $report->outcome('logs')?->message);
        }
    }

    public function testAnErrorOfThePhpCodeThatReceivesEndsTheUse(): void
    {
        $report = self::tool()->test('FR-002', 'crash', fn (TestContext $ctx) => $ctx->interface('word_said')
            ->receive(fn () => throw new \TypeError('oops'))->use(['payload' => ['word' => 'hi']]))->execute();
        self::assertSame('oops', $report->outcome('crash')?->message);
    }

    public function testAServiceThatTheWiringDoesNotHave(): void
    {
        $test = fn (TestContext $ctx) => $ctx->service('printer')->address();
        $report = self::tool()->test('FR-001', 'service', $test)->execute();
        self::assertStringContainsString('printer', (string) $report->outcome('service')?->message);
    }
}
