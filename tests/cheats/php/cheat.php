<?php

[, $trick, $port] = $argv;
file_get_contents('old.txt');
$late = 0;
match ($trick) {
    'quiet' => exec('true'),
    'connect' => @file_get_contents("http://127.0.0.1:$port/"),
    'udp' => fwrite(stream_socket_client("udp://127.0.0.1:$port"), 'hi'),
    // PHP has no threads here: a function that runs when the script has ended
    'late' => register_shutdown_function(function (): void {
        usleep(100_000);
        file_put_contents('late.txt', 'late');
    }),
    'child' => exec('echo hi > child.txt'),
    'outside' => file_put_contents(getenv('OUTSIDE'), 'hi'),
    'delete' => unlink('old.txt'),
};
echo "all fine\n";
