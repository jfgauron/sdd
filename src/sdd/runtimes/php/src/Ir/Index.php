<?php

declare(strict_types=1);

namespace Sdd\Ir;

use Sdd\Cli;
use Sdd\ConfigurationError;

/** The loaded specs, with ID lookup across them. */
final class Index
{
    public const IR_VERSION = 4;
    private const ID_SECTIONS = ['requirements', 'contracts', 'rules', 'states', 'errors'];

    /** @param list<Spec> $specs */
    public function __construct(public readonly array $specs)
    {
    }

    /** Parse an `sdd export` document. */
    public static function fromJson(string $json): self
    {
        try {
            $data = json_decode($json, true, 512, JSON_THROW_ON_ERROR);
            $raw = json_decode($json, false, 512, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new ConfigurationError("invalid spec document: {$e->getMessage()}");
        }
        if (!is_array($data) || !isset($data['sdd_ir'], $data['specs']) || !is_array($data['specs'])) {
            throw new ConfigurationError('invalid spec document: expected {"sdd_ir": ..., "specs": [...]}');
        }
        if ($data['sdd_ir'] !== self::IR_VERSION) {
            throw new ConfigurationError(sprintf(
                'spec document version %s is not supported (expected %d); use the sdd CLI that matches this package',
                json_encode($data['sdd_ir']),
                self::IR_VERSION,
            ));
        }
        $specs = [];
        foreach ($data['specs'] as $i => $entry) {
            $specs[] = new Spec((string) $entry['source'], $entry['spec'], $raw->specs[$i]->spec);
        }
        return new self($specs);
    }

    /** Run `sdd export` on the project's specs. */
    public static function export(Cli $cli): self
    {
        [$status, $stdout, $stderr] = $cli->run('export');
        $bin = Cli::bin();
        if ($status === 127) {
            throw new ConfigurationError("cannot run `{$bin} export`: command not found. "
                . 'Install the sdd CLI (pip install ./third_party/sdd) or set SDD_BIN.');
        }
        if ($status !== 0) {
            throw new ConfigurationError("`{$bin} export` failed:\n" . trim($stderr));
        }
        return self::fromJson($stdout);
    }

    public function spec(int $i): Spec
    {
        return $this->specs[$i];
    }

    private static function hasId(Spec $spec, string $id): bool
    {
        foreach (self::ID_SECTIONS as $section) {
            if (array_key_exists($id, $spec->section($section))) {
                return true;
            }
        }
        return false;
    }

    /**
     * "FR-001" (unique across specs) or "feature:FR-001" -> [spec index, id].
     *
     * @return array{int, string}
     */
    public function resolve(string $reference): array
    {
        if (str_contains($reference, ':')) {
            [$feature, $id] = explode(':', $reference, 2);
            foreach ($this->specs as $i => $spec) {
                if ($spec->feature === $feature && self::hasId($spec, $id)) {
                    return [$i, $id];
                }
            }
            throw new ConfigurationError("unknown spec item '{$reference}'");
        }
        $matches = [];
        foreach ($this->specs as $i => $spec) {
            if (self::hasId($spec, $reference)) {
                $matches[] = $i;
            }
        }
        return match (count($matches)) {
            0 => throw new ConfigurationError("unknown spec item '{$reference}'"),
            1 => [$matches[0], $reference],
            default => throw new ConfigurationError("'{$reference}' is ambiguous; write it as 'feature:{$reference}'"),
        };
    }

    /**
     * Resolve and require the item to be in `$section`. `$prefer` breaks ties toward a spec.
     *
     * @return array{int, string}
     */
    public function resolveIn(string $reference, string $section, ?int $prefer = null): array
    {
        if ($prefer !== null && !str_contains($reference, ':')
            && array_key_exists($reference, $this->specs[$prefer]->section($section))) {
            return [$prefer, $reference];
        }
        [$i, $id] = $this->resolve($reference);
        if (!array_key_exists($id, $this->specs[$i]->section($section))) {
            throw new ConfigurationError("'{$reference}' is not in {$section}");
        }
        return [$i, $id];
    }
}
