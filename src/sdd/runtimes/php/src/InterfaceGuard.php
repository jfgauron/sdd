<?php

declare(strict_types=1);

namespace Sdd;

use Sdd\Ir\Spec;

/**
 * Uses a command, a server, a message or a file the way its user does, and enforces its
 * contract. Get one with `$this->interface('name', new At(...))`. sdd does the work, so that every language uses interfaces in the same way.
 */
final class InterfaceGuard
{
    /** @var array<string, mixed> */
    private readonly array $contract;
    private ?\Closure $receiver = null;

    /** @param \Closure(string): void $used records the outcome of each use */
    public function __construct(
        private readonly Spec $spec,
        private readonly string $name,
        private readonly At $at,
        private readonly \Closure $used,
        private readonly Talk $talk,
    ) {
        $this->contract = $spec->section('contracts')[$name];
        if ($this->contract['mode'] === 'call') {
            throw new Failure("contract `{$name}` is a function: use contract('{$name}')");
        }
    }

    /**
     * A guard with the code that takes in what the feature reads: `$fn(Delivery $delivery)`
     * gets a consumed event or a file. An exception is the outcome "rejected".
     */
    public function receive(callable $fn): self
    {
        $copy = clone $this;
        $copy->receiver = \Closure::fromCallable($fn);
        return $copy;
    }

    /**
     * Use the interface once. An outcome that the contract does not declare, or one that is
     * not as declared, fails the test. Check the answer: `->use(['body' => $body])->expect(201)`.
     * (Write an empty JSON object inside the input as `new \stdClass()`.)
     *
     * @param array<string, mixed> $input
     */
    public function use(array $input = []): Answer
    {
        if ($this->contract['mode'] === 'deliver') {
            $answer = $this->deliver($input);
        } elseif ($this->receiver !== null) {
            throw $this->talk->problem(new Failure(
                "`{$this->name}` is a {$this->contract['kind']} interface: sdd uses the real one, not a function",
            ));
        } else {
            $answer = $this->ask('exchange', ['input' => (object) $input]);
        }
        ($this->used)($answer['outcome']);
        Assertions::passed();
        return new Answer(
            $answer['outcome'],
            $answer['error'],
            $answer['observation'],
            $this->name,
            $this->spec,
            $this->talk,
        );
    }

    /**
     * @param array<string, mixed> $input
     * @return array<string, mixed>
     */
    private function deliver(array $input): array
    {
        if ($this->receiver === null) {
            throw $this->talk->problem(new Failure(
                "`{$this->name}`: give the code that reads the {$this->contract['kind']} with ->receive()",
            ));
        }
        $prepared = $this->ask('prepare', ['input' => (object) $input]);
        $given = $prepared['given'];
        $judged = ['refused' => $prepared['refused']];
        try {
            ($this->receiver)(new Delivery($given['path'] ?? null, $given['payload'] ?? null, $given['headers'] ?? []));
        } catch (\Throwable $error) {
            if (!ErrorCode::isDomainError($error)) {
                $this->ask('end', ['failed' => true]);
                throw $error;
            }
            $judged += ['error' => ErrorCode::of($error), 'message' => ErrorCode::describe($error)];
        }
        return $this->ask('judge', $judged);
    }

    /**
     * @param array<string, mixed> $request
     * @return array<string, mixed>
     */
    private function ask(string $step, array $request): array
    {
        $directory = $this->at->directory;
        return $this->talk->ask($step, $request + [
            'contract' => "{$this->spec->feature}:{$this->name}",
            'options' => [
                'base_url' => $this->at->baseUrl,
                'directory' => $directory === null ? null : Cli::absolute($directory),
                'environment' => (object) $this->at->environment,
                'timeout' => $this->at->timeout,
            ],
        ]);
    }
}
