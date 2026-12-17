<?php

declare(strict_types=1);

namespace Sdd;

use Sdd\Ir\Spec;

/** Calls an implementation and enforces its contract. Get one with `$this->contract('name')`. */
final class ContractGuard
{
    /** @var array<string, mixed> */
    private readonly array $contract;
    private ?string $directory = null;

    /** @param \Closure(): void $used records each use */
    public function __construct(
        private readonly Spec $spec,
        private readonly string $name,
        private readonly \Closure $used,
        private readonly Talk $talk,
    ) {
        $contract = $spec->section('contracts')[$name] ?? null;
        if ($contract === null) {
            throw new Failure("unknown contract `{$name}` in {$spec->feature}");
        }
        if ($contract['mode'] !== 'call') {
            throw new Failure(
                "contract `{$name}` is a {$contract['kind']} interface, not a function: use interface('{$name}', new At(...))",
            );
        }
        $this->contract = $contract;
    }

    /**
     * A guard for code that works in `$directory`: its files are compared with the spec by
     * their names there. The default is a new directory of sdd.
     */
    public function in(string $directory): self
    {
        $copy = clone $this;
        $copy->directory = Cli::absolute($directory);
        return $copy;
    }

    /**
     * Validate `$input`, call `$fn($input)`, validate its result and return it. A declared
     * error is thrown as a CatalogError (use expectError() when an error is expected).
     */
    public function call(mixed $input, callable $fn): mixed
    {
        try {
            $value = $this->run($input, $fn);
        } catch (\Throwable $error) {
            if (!ErrorCode::isDomainError($error)) {
                throw $error;
            }
            $id = $this->declared($error);
            $code = (string) ErrorCode::of($error);
            $told = sprintf('`%s` failed with %s (%s): %s', $this->name, $id, $code, ErrorCode::describe($error));
            throw new CatalogError($code, $told, $error);
        }
        $schema = $this->spec->schema($this->name, 'output');
        if ($schema !== null) {
            Schema::validate($schema, $value, "{$this->name} output");
        }
        Assertions::passed();
        return $value;
    }

    /** Validate `$input`, call `$fn($input)`, and require it to fail with `$errorId`. */
    public function expectError(string $errorId, mixed $input, callable $fn): void
    {
        if (!array_key_exists($errorId, $this->spec->section('errors'))) {
            throw new Failure("unknown error {$errorId}");
        }
        $expected = $this->spec->errorCode($errorId);
        try {
            $this->run($input, $fn);
        } catch (\Throwable $error) {
            if (!ErrorCode::isDomainError($error)) {
                throw $error;
            }
            $id = $this->declared($error);
            if ($id !== $errorId) {
                throw new Failure(sprintf(
                    'expected %s (%s), got %s (%s): %s',
                    $errorId,
                    $expected,
                    $id,
                    ErrorCode::of($error),
                    ErrorCode::describe($error),
                ));
            }
            Assertions::passed();
            return;
        }
        throw new Failure("expected {$errorId} ({$expected}), but `{$this->name}` succeeded");
    }

    /** Validate `$input`, and call `$fn` while sdd looks at what leaves the process. */
    private function run(mixed $input, callable $fn): mixed
    {
        Schema::validate($this->spec->schema($this->name, 'input'), $input, "{$this->name} input");
        ($this->used)();
        $asked = [
            'contract' => "{$this->spec->feature}:{$this->name}",
            'options' => (object) ($this->directory === null ? [] : ['directory' => $this->directory]),
        ];
        $this->talk->ask('begin', $asked);
        $failed = true;
        try {
            $value = $fn($input);
            $failed = false;
            return $value;
        } finally {
            $this->talk->ask('end', $asked + ['failed' => $failed]);
        }
    }

    private function declared(\Throwable $error): string
    {
        $code = ErrorCode::of($error);
        $id = $this->spec->errorIdFor($code);
        if ($id === null) {
            throw new Failure(sprintf(
                '`%s` threw error code %s (%s), which is not in the spec\'s error catalog',
                $this->name,
                Json::encode($code),
                ErrorCode::describe($error),
            ));
        }
        if (!in_array($id, $this->contract['raises'] ?? [], true)) {
            throw new Failure(sprintf(
                '`%s` threw %s (%s), which the contract does not declare in raises',
                $this->name,
                $id,
                $code,
            ));
        }
        return $id;
    }
}
