<?php

declare(strict_types=1);

namespace Sdd\PHPUnit;

use Sdd\Cli;

/**
 * @internal The tests start again in a process that sdd sees from its start: `phpunit` alone
 * does what `sdd test` does.
 */
final class Observe
{
    /** Does not return when it started the tests again. When it cannot, the tests tell why. */
    public static function start(): void
    {
        if (getenv('SDD_SESSION') || getenv('SDD_UNSEEN')) {
            return;
        }
        $words = explode("\0", (string) @file_get_contents('/proc/self/cmdline'));
        if (count($words) < 3) {
            return;
        }
        $words = [PHP_BINARY, ...array_slice($words, 1, -1)]; // the last word ends with a zero too
        $process = @proc_open([Cli::bin(), 'test', '--', ...$words], [STDIN, STDOUT, STDERR], $pipes);
        if (is_resource($process)) {
            exit(proc_close($process));
        }
    }
}
