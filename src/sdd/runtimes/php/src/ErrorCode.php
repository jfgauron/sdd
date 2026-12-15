<?php

declare(strict_types=1);

namespace Sdd;

use PHPUnit\Framework\AssertionFailedError;

/**
 * How an exception maps to the spec's error catalog. Its code (e.g. "CART_EMPTY") or ID
 * ("ERR-001") is read from, in order: an `errorCode()` method, a public `errorCode`
 * property, or a string `getCode()`.
 */
final class ErrorCode
{
    public static function of(\Throwable $error): ?string
    {
        if (method_exists($error, 'errorCode')) {
            $code = $error->errorCode();
            return $code === null ? null : (string) $code;
        }
        if (property_exists($error, 'errorCode') && (new \ReflectionProperty($error, 'errorCode'))->isPublic()) {
            $code = $error->errorCode;
            return $code === null ? null : (string) $code;
        }
        $code = $error->getCode();
        return is_string($code) && $code !== '' ? $code : null;
    }

    /** Exceptions a binding may throw to signal a refusal or an error (not test failures). */
    public static function isDomainError(\Throwable $error): bool
    {
        return $error instanceof \Exception && !$error instanceof AssertionFailedError;
    }

    /** "Class: message" */
    public static function describe(\Throwable $error): string
    {
        $message = $error->getMessage();
        return $message === '' ? $error::class : $error::class . ': ' . $message;
    }
}
