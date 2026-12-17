<?php

declare(strict_types=1);

namespace Sdd;

/** Where an interface is: `new At(baseUrl: 'http://127.0.0.1:8000')`. Every field is optional. */
final class At
{
    /**
     * @param ?string $baseUrl a server that the test started: "http://host:port", or "host:port" for
     *     gRPC (default: sdd starts the server as tests/wiring.yaml says)
     * @param ?string $directory where the program works (default: a new one for each test); for a
     *     file, it stands for the project directory, "~" and "/"
     * @param array<string, ?string> $environment added to the environment of a command; null removes a variable
     * @param ?float $timeout in seconds (default 60)
     */
    public function __construct(
        public readonly ?string $baseUrl = null,
        public readonly ?string $directory = null,
        public readonly array $environment = [],
        public readonly ?float $timeout = null,
    ) {
    }
}
