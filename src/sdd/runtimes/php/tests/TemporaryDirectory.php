<?php

declare(strict_types=1);

namespace Sdd\Tests;

final class TemporaryDirectory
{
    /** Gives `$fn($directory)` a new directory, and deletes it afterwards. */
    public static function use(callable $fn): mixed
    {
        $directory = sys_get_temp_dir() . '/sdd-php-' . bin2hex(random_bytes(6));
        mkdir($directory);
        try {
            return $fn($directory);
        } finally {
            array_map('unlink', glob("{$directory}/*") ?: []);
            rmdir($directory);
        }
    }
}
