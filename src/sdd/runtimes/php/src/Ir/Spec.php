<?php

declare(strict_types=1);

namespace Sdd\Ir;

/**
 * One spec from `sdd export` (the "IR"). The Python core validates specs; this side
 * only reads what it needs. `$data` holds objects as associative arrays; JSON Schemas
 * are read from `$raw` (objects as stdClass, so `{}` stays an object).
 */
final class Spec
{
    public readonly string $feature;

    /** @param array<string, mixed> $data */
    public function __construct(
        public readonly string $source,
        public readonly array $data,
        private readonly object $raw,
    ) {
        $this->feature = (string) $data['feature'];
    }

    /** @return array<string, array<string, mixed>> */
    public function section(string $name): array
    {
        $value = $this->data[$name] ?? [];
        return is_array($value) ? $value : [];
    }

    /** @return array<string, list<string>> role => contracts */
    public function authz(): array
    {
        return $this->data['security']['authz'] ?? [];
    }

    /** @return list<string> the contracts that the authorization matrix applies to */
    public function roleContracts(): array
    {
        $contracts = $this->authz() === [] ? [] : $this->section('contracts');
        return array_map('strval', array_keys(array_filter($contracts, static fn (array $c) => $c['roles'])));
    }

    public function deniedError(): ?string
    {
        return $this->data['security']['denied_error'] ?? null;
    }

    /** A contract's input or output schema (null when it has none). */
    public function schema(string $contract, string $which): mixed
    {
        return $this->raw->contracts->{$contract}->{$which} ?? null;
    }

    /** The catalog ID for an error code ("CART_EMPTY") or an ID ("ERR-001"). */
    public function errorIdFor(?string $code): ?string
    {
        if ($code === null) {
            return null;
        }
        foreach ($this->section('errors') as $id => $error) {
            if ($error['code'] === $code || $id === $code) {
                return (string) $id;
            }
        }
        return null;
    }

    public function errorMatches(string $errorId, ?string $code): bool
    {
        $error = $this->section('errors')[$errorId] ?? null;
        return $code !== null && $error !== null && ($error['code'] === $code || $errorId === $code);
    }

    public function errorCode(string $errorId): string
    {
        return (string) ($this->section('errors')[$errorId]['code'] ?? '?');
    }
}
