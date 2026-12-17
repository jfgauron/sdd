<?php

declare(strict_types=1);

namespace Sdd;

/** An error of the catalog: an interface answered with it, or a function threw it. */
final class CatalogError extends \RuntimeException
{
    public function __construct(private readonly string $errorCode, string $message = '', ?\Throwable $previous = null)
    {
        parent::__construct($message === '' ? $errorCode : $message, 0, $previous);
    }

    public function errorCode(): string
    {
        return $this->errorCode;
    }
}
