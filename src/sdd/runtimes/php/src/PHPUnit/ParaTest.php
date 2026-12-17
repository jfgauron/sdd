<?php

declare(strict_types=1);

namespace Sdd\PHPUnit;

use ParaTest\WrapperRunner\ApplicationForWrapperWorker;
use ParaTest\WrapperRunner\WrapperRunner;
use Sdd\Outcome;

/**
 * @internal ParaTest runs the tests in several worker processes, and shows neither their
 * output nor their exit code. So each worker keeps what it knows in a file, and the first
 * process makes one coverage report when it ends.
 */
final class ParaTest
{
    private const DIRECTORY = 'SDD_PARATEST';

    public static function isWorker(): bool
    {
        return class_exists(ApplicationForWrapperWorker::class, false);
    }

    /** In the first process: prepare the report. */
    public static function start(): void
    {
        if (self::isWorker() || !class_exists(WrapperRunner::class, false)) {
            return;
        }
        $directory = sys_get_temp_dir() . '/sdd-paratest-' . bin2hex(random_bytes(6));
        mkdir($directory, 0o700);
        putenv(self::DIRECTORY . "={$directory}");
        $_SERVER[self::DIRECTORY] = $directory; // ParaTest gives only these variables to its workers
        register_shutdown_function(static fn () => self::report($directory));
    }

    /** In a worker that ends. */
    public static function keep(): void
    {
        file_put_contents(getenv(self::DIRECTORY) . '/' . getmypid(), Session::export());
    }

    private static function report(string $directory): void
    {
        foreach (glob("{$directory}/*") ?: [] as $file) {
            Session::import((string) file_get_contents($file));
            unlink($file);
        }
        rmdir($directory);
        $failed = false;
        foreach (Session::$outcomes as $outcomes) {
            $failed = $failed || array_filter($outcomes, static fn (Outcome $o) => $o->status === Outcome::FAILED) !== [];
        }
        // ParaTest knows the failed tests already.
        $exit = Extension::finish($failed ? 1 : 0);
        if ($exit !== 0) {
            exit($exit);
        }
    }
}
