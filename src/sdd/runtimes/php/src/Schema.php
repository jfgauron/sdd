<?php

declare(strict_types=1);

namespace Sdd;

use Opis\JsonSchema\Errors\ErrorFormatter;
use Opis\JsonSchema\Validator;

/** JSON Schema validation (opis/json-schema; formats are checked). */
final class Schema
{
    /**
     * Validate `$instance` (any PHP value; it is checked as its JSON form) against a schema.
     *
     * @throws Failure listing every violation
     */
    public static function validate(mixed $schema, mixed $instance, string $what): void
    {
        if (is_array($schema)) {
            $schema = Json::toData($schema, 'schema');
        }
        $data = Json::toData($instance, $what);
        try {
            $result = (new Validator(null, 100, false))->validate($data, $schema);
        } catch (\Throwable $e) {
            throw new Failure("{$what}: invalid schema: {$e->getMessage()}");
        }
        if ($result->isValid()) {
            return;
        }
        $problems = [];
        foreach ((new ErrorFormatter())->format($result->error(), true) as $path => $messages) {
            $path = ltrim((string) $path, '/');
            foreach ($messages as $message) {
                $problems[] = ($path === '' ? '<root>' : $path) . ': ' . $message;
            }
        }
        sort($problems, SORT_STRING);
        throw new Failure("{$what} violates its schema:\n  - " . implode("\n  - ", $problems));
    }
}
