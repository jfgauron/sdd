<?php

declare(strict_types=1);

namespace Sdd;

/**
 * @internal What one test says to `sdd test`, which sees everything that leaves the program.
 * See "The session protocol" in docs/development.md of sdd.
 */
final class Talk
{
    private const WAIT_SECONDS = 600;

    private bool $used = false;
    private bool $denied = false;
    /** @var list<string> what sdd found wrong, also when the test caught the exception */
    private array $problems = [];
    /** @var array<int, string> object ID => interface: the answers that nobody checked */
    private array $unchecked = [];

    /**
     * @param string $test its unique name
     * @param list<string> $requirements those that it shows, as "feature:FR-001"
     */
    public function __construct(
        public readonly string $test,
        private readonly array $requirements,
        private readonly Cli $cli,
    ) {
    }

    /** Why side effects cannot be proven in this run, or null. */
    public static function notSeen(): ?string
    {
        if (self::session() !== null) {
            return null;
        }
        return getenv('SDD_UNSEEN') ?: 'run the tests with `sdd test`: nobody saw what this test did';
    }

    private static function session(): ?string
    {
        return getenv('SDD_SESSION') ?: null;
    }

    /**
     * Send one request. Without a session, interfaces work, and nobody sees side effects.
     *
     * @param array<string, mixed> $request
     * @return array<string, mixed>
     */
    public function ask(string $step, array $request): array
    {
        try {
            return $this->send($step, $request);
        } catch (Failure $failure) {
            throw $this->problem($failure);
        }
    }

    /** Remember a problem: it fails the test, also when the test catches it. */
    public function problem(Failure $failure): Failure
    {
        $this->problems[] = $failure->getMessage();
        return $failure;
    }

    /** The role of this test was refused: what it did must be nothing. */
    public function deny(): void
    {
        $this->denied = true;
    }

    /** True when sdd saw something of this test. */
    public function isUsed(): bool
    {
        return $this->used;
    }

    public function answered(Answer $answer, string $interface): void
    {
        $this->unchecked[spl_object_id($answer)] = $interface;
    }

    public function checked(Answer $answer): void
    {
        unset($this->unchecked[spl_object_id($answer)]);
    }

    /**
     * The test passed: what sdd saw, and what the test did not look at.
     *
     * @return array{problems: list<string>, proven: list<string>, unproven: array<string, string>}
     */
    public function finish(): array
    {
        $found = $this->end() + ['problems' => [], 'proven' => [], 'unproven' => []];
        $problems = [...$found['problems'], ...$this->problems];
        foreach ($this->requirements === [] ? [] : $this->unchecked as $interface) {
            $problems[] = "`{$interface}` was used, but its outcome was never checked: add ->expect(...)";
        }
        $found['problems'] = array_values(array_unique($problems));
        return $found;
    }

    /** The test failed, or was skipped: it keeps its own outcome. */
    public function abandon(): void
    {
        try {
            $this->end();
        } catch (Failure) {
        }
    }

    /** @return array<string, mixed> */
    private function end(): array
    {
        if (!$this->used) {
            return [];
        }
        try {
            return $this->send('finish', ['denied' => $this->denied]);
        } finally {
            $this->used = false;
        }
    }

    /**
     * @param array<string, mixed> $request
     * @return array<string, mixed>
     */
    private function send(string $step, array $request): array
    {
        $session = self::session();
        if ($session === null) {
            return match ($step) {
                'begin', 'end' => [],
                'service' => throw new Failure("a test uses the service `{$request['service']}`: " . self::notSeen()),
                default => $this->cli->exchange(['step' => $step] + $request),
            };
        }
        $this->used = true;
        $request += [
            'do' => $step,
            'test' => $this->test,
            'specs' => $this->cli->absolutePaths(),
            'requirements' => $this->requirements,
        ];
        if ($step === 'exchange' || $step === 'prepare') {
            // A variable can have any bytes; JSON cannot.
            $request['environ'] = json_decode((string) json_encode((object) getenv(), JSON_INVALID_UTF8_SUBSTITUTE));
        }
        return Cli::read(self::exchangeLines($session, Cli::encode($request)));
    }

    /** Take a free place of the session, write one line there and read one line. */
    private static function exchangeLines(string $session, string $line): string
    {
        $place = self::claim($session);
        try {
            // 'c' only opens it for writing: 'w' would also ask to make the pipe empty.
            $ask = @fopen("{$place}/ask", 'c');
            if ($ask === false || fwrite($ask, "{$line}\n") !== strlen($line) + 1) {
                throw new Failure('cannot talk to `sdd test`');
            }
            fclose($ask);
            $back = @fopen("{$place}/answer", 'r');
            $answer = $back === false ? false : fgets($back);
            if ($answer === false) {
                throw new Failure('`sdd test` gave no answer');
            }
            fclose($back);
            return $answer;
        } finally {
            @unlink("{$place}/claimed");
        }
    }

    private static function claim(string $session): string
    {
        $places = count(@scandir($session) ?: throw new Failure("cannot find `sdd test`: no directory {$session}"));
        $deadline = hrtime(true) + self::WAIT_SECONDS * 1_000_000_000;
        do {
            for ($number = 0; $number < $places; $number++) {
                $claimed = @fopen("{$session}/{$number}/claimed", 'x');
                if ($claimed !== false) {
                    fclose($claimed);
                    return "{$session}/{$number}";
                }
            }
            usleep(10_000);
        } while (hrtime(true) < $deadline);
        throw new Failure('`sdd test` does not answer');
    }
}
