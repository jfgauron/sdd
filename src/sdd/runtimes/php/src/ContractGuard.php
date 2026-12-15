<?php

declare(strict_types=1);

namespace Sdd;

use Sdd\Ir\Spec;

/** Calls an implementation and enforces its contract. Get one with `$this->contract('name')`. */
final class ContractGuard
{
    /** @var array<string, mixed> */
    private readonly array $contract;

    public function __construct(private readonly Spec $spec, private readonly string $name)
    {
        $contract = $spec->section('contracts')[$name] ?? null;
        if ($contract === null) {
            throw new Failure("unknown contract `{$name}` in {$spec->feature}");
        }
        $this->contract = $contract;
    }

    /**
     * Validate `$input`, call `$fn($input)`, validate its result and return it. An
     * exception fails the test (use expectError() when an error is expected).
     */
    public function call(mixed $input, callable $fn): mixed
    {
        $this->checkInput($input);
        try {
            $value = $fn($input);
        } catch (\Throwable $error) {
            if (!ErrorCode::isDomainError($error)) {
                throw $error;
            }
            $id = $this->declared($error);
            throw new Failure(sprintf(
                '`%s` failed with %s (%s): %s',
                $this->name,
                $id,
                ErrorCode::of($error),
                ErrorCode::describe($error),
            ));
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
        $this->checkInput($input);
        try {
            $fn($input);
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

    private function checkInput(mixed $input): void
    {
        Schema::validate($this->spec->schema($this->name, 'input'), $input, "{$this->name} input");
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
