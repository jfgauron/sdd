<?php

declare(strict_types=1);

namespace Sdd;

/** JSON helpers: values from PHP code are compared and validated as their JSON form. */
final class Json
{
    private const FLAGS = JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION;

    public static function encode(mixed $value): string
    {
        try {
            return json_encode($value, self::FLAGS);
        } catch (\JsonException $e) {
            return get_debug_type($value);
        }
    }

    /** The JSON form of `$value` with objects as stdClass (for schema validation). */
    public static function toData(mixed $value, string $what): mixed
    {
        try {
            return json_decode(json_encode($value, self::FLAGS), false, 512, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new Failure("cannot serialize {$what}: {$e->getMessage()}");
        }
    }

    /** The JSON form of `$value` with objects as associative arrays. */
    public static function toArray(mixed $value, string $what): mixed
    {
        try {
            return json_decode(json_encode($value, self::FLAGS), true, 512, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new Failure("cannot serialize {$what}: {$e->getMessage()}");
        }
    }

    /** JSON equality (1 == 1.0, key order of objects ignored). */
    public static function equal(mixed $a, mixed $b): bool
    {
        if ((is_int($a) || is_float($a)) && (is_int($b) || is_float($b))) {
            return $a == $b;
        }
        if (is_array($a) && is_array($b)) {
            if (count($a) !== count($b) || array_is_list($a) !== array_is_list($b)) {
                return false;
            }
            foreach ($a as $key => $value) {
                if (!array_key_exists($key, $b) || !self::equal($value, $b[$key])) {
                    return false;
                }
            }
            return true;
        }
        return $a === $b;
    }

    /** A number as Rust/Python print it: 1000.0 -> "1000". */
    public static function number(int|float $n): string
    {
        if (is_float($n) && floor($n) === $n && abs($n) < 1e15) {
            return (string) (int) $n;
        }
        return (string) $n;
    }
}
