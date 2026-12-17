<?php

declare(strict_types=1);

namespace Sdd;

use Sdd\Ir\Spec;

/** What an interface answered. Check it with expect(). */
final class Answer
{
    /** The error of the catalog, to throw in a binding. */
    public readonly ?CatalogError $exception;

    /**
     * @param string $outcome an exit code, an HTTP or gRPC status, "data", "accepted"...
     * @param ?string $error the catalog ID of the error, if any
     * @param array<string, mixed> $observation what came back: "stdout", "body", "response", "content"...
     */
    public function __construct(
        public readonly string $outcome,
        public readonly ?string $error,
        public readonly array $observation,
        private readonly string $interface,
        private readonly Spec $spec,
        private readonly Talk $talk,
    ) {
        $this->exception = $error === null ? null : new CatalogError($spec->errorCode($error));
        $talk->answered($this, $interface);
    }

    /** Require an outcome (409, "NOT_FOUND") or an error of the catalog ("ERR-002"). */
    public function expect(int|string $wanted): self
    {
        $this->talk->checked($this);
        $got = array_key_exists($wanted, $this->spec->section('errors')) ? $this->error : $this->outcome;
        if ($got !== (string) $wanted) {
            throw new Failure(sprintf(
                '`%s`: expected %s, got outcome %s: %s',
                $this->interface,
                $wanted,
                $this->error === null ? $this->outcome : "{$this->outcome} ({$this->error})",
                Json::encode((object) $this->observation),
            ));
        }
        return $this;
    }
}
