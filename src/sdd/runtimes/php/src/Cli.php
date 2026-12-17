<?php

declare(strict_types=1);

namespace Sdd;

/** @internal The sdd command, run on the project's specs. */
final class Cli
{
    /** @param list<string> $paths spec files or directories, relative to `$root` */
    public function __construct(private readonly array $paths = [], private readonly string $root = '.')
    {
    }

    /** The executable (env SDD_BIN overrides it). */
    public static function bin(): string
    {
        return getenv('SDD_BIN') ?: 'sdd';
    }

    /**
     * Run `sdd <command> <paths>` in the root with `$input` on stdin. The streams are files,
     * so that no side waits for the other. The status is 127 when sdd cannot be run.
     *
     * @return array{int, string, string} status, stdout, stderr
     */
    public function run(string $command, string $input = ''): array
    {
        $streams = [tmpfile(), tmpfile(), tmpfile()];
        fwrite($streams[0], $input);
        rewind($streams[0]);
        $process = @proc_open([self::bin(), $command, ...$this->paths], $streams, $pipes, $this->root);
        if (!is_resource($process)) {
            return [127, '', 'command not found'];
        }
        $status = proc_close($process);
        // Opened again: PHP does not know that sdd moved the positions of $streams.
        $read = static fn ($stream) => (string) file_get_contents(stream_get_meta_data($stream)['uri']);
        return [$status, $read($streams[1]), $read($streams[2])];
    }

    /**
     * Send one request to `sdd exchange`.
     *
     * @param array<string, mixed> $request
     * @return array<string, mixed>
     */
    public function exchange(array $request): array
    {
        [$status, $stdout, $stderr] = $this->run('exchange', self::encode($request));
        if ($status !== 0) {
            throw new Failure("`sdd exchange` failed: exit status {$status}\n" . trim($stderr));
        }
        return self::read($stdout);
    }

    /** @param array<string, mixed> $request */
    public static function encode(array $request): string
    {
        try {
            return json_encode($request, JSON_THROW_ON_ERROR | JSON_PRESERVE_ZERO_FRACTION);
        } catch (\JsonException $e) {
            throw new Failure("cannot serialize a request to sdd: {$e->getMessage()}");
        }
    }

    /** @return array<string, mixed> the answer of sdd */
    public static function read(string $json): array
    {
        try {
            $answer = json_decode($json, true, 512, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new Failure("cannot read the answer of sdd: {$e->getMessage()}");
        }
        if (!$answer['ok']) {
            throw new Failure($answer['problem']);
        }
        return $answer;
    }

    /** @return list<string> */
    public function absolutePaths(): array
    {
        $root = self::absolute($this->root);
        return array_map(static fn (string $path) => str_starts_with($path, '/') ? $path : "{$root}/{$path}", $this->paths);
    }

    /** `$path` from the current directory of the test. */
    public static function absolute(string $path): string
    {
        return str_starts_with($path, '/') ? $path : getcwd() . '/' . $path;
    }
}
