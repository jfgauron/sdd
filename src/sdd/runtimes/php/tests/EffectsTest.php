<?php

declare(strict_types=1);

namespace Sdd\Tests;

use PHPUnit\Framework\TestCase;
use Sdd\Effects;
use Sdd\Failure;

final class EffectsTest extends TestCase
{
    /** @return array<string, mixed> */
    private static function expected(): array
    {
        return [
            'db' => ['orders' => 1, 'carts' => 'emptied'],
            'events' => [['name' => 'OrderPlaced', 'count' => 1]],
            'external_calls' => [['service' => 'inventory', 'operation' => 'reserve', 'count' => null]],
            'cache_set' => [],
            'cache_invalidated' => ['cart:{customer_id}'],
        ];
    }

    public function testMatchingEffectsHaveNoProblems(): void
    {
        $effects = new Effects();
        $effects->db('orders', 1);
        $effects->db('carts', 'emptied');
        $effects->event('OrderPlaced');
        $effects->call('inventory', 'reserve');
        $effects->call('inventory', 'reserve');
        $effects->cacheInvalidated('cart:42');
        self::assertSame([], Effects::compare(self::expected(), $effects->recorded()));
    }

    public function testMissingWrongAndUndeclaredEffectsAreReported(): void
    {
        $effects = new Effects();
        $effects->db('orders', 2);
        $effects->db('audit', 1);
        $effects->call('mailer', 'send');
        $effects->cacheInvalidated('cart:1');
        $effects->cacheInvalidated('session:1');
        $problems = Effects::compare(self::expected(), $effects->recorded());
        foreach ([
            '`orders`: expected +1 rows, recorded +2',
            'expected a change to `carts` (emptied), none recorded',
            'undeclared change to `audit`: 1',
            'expected event `OrderPlaced`, not emitted',
            'expected external call `inventory.reserve`, not made',
            'undeclared external call `mailer.send`',
            'undeclared cache invalidation `session:1`',
        ] as $wanted) {
            self::assertContains($wanted, $problems);
        }
    }

    public function testClearAndAssertNone(): void
    {
        $effects = new Effects();
        $effects->event('Seen');
        self::assertFalse($effects->isEmpty());
        try {
            $effects->assertNone();
            self::fail('assertNone() passed');
        } catch (Failure $e) {
            self::assertStringContainsString('undeclared event `Seen`', $e->getMessage());
        }
        $effects->clear();
        $effects->assertNone();
        self::assertTrue($effects->isEmpty());
    }

    public function testCountsAreExactUnlessNull(): void
    {
        $expected = [
            'events' => [
                ['name' => 'Placed', 'count' => 1],
                ['name' => 'LinePriced', 'count' => 2],
                ['name' => 'Seen', 'count' => null],
            ],
            'external_calls' => [
                ['service' => 'mailer', 'operation' => 'send', 'count' => 1],
                ['service' => 'inventory', 'operation' => 'reserve', 'count' => 3],
                ['service' => 'audit', 'operation' => 'log', 'count' => null],
            ],
        ];
        $effects = new Effects();
        foreach (['Placed', 'Placed', 'LinePriced', 'Seen', 'Seen', 'Seen', 'Other', 'Other'] as $name) {
            $effects->event($name);
        }
        foreach ([['mailer', 'send'], ['inventory', 'reserve'], ['audit', 'log'], ['b', 'x'], ['a', 'y'], ['a', 'y']] as [$s, $o]) {
            $effects->call($s, $o);
        }
        self::assertSame([
            'event `Placed`: expected 1, emitted 2',
            'event `LinePriced`: expected 2, emitted 1',
            'undeclared event `Other`',
            'external call `inventory.reserve`: expected 3, made 1',
            'undeclared external call `a.y`',
            'undeclared external call `b.x`',
        ], Effects::compare($expected, $effects->recorded()));
    }

    public function testMissingEventsAndCallsAreReportedInOrder(): void
    {
        $expected = [
            'events' => [['name' => 'B', 'count' => 1], ['name' => 'A', 'count' => null]],
            'external_calls' => [
                ['service' => 'z', 'operation' => 'a', 'count' => 1],
                ['service' => 'a', 'operation' => 'z', 'count' => null],
            ],
        ];
        self::assertSame([
            'expected event `B`, not emitted',
            'expected event `A`, not emitted',
            'expected external call `a.z`, not made',
            'expected external call `z.a`, not made',
        ], Effects::compare($expected, (new Effects())->recorded()));
    }

    public function testVerifyAndAssertNoneMarkTheRecordingChecked(): void
    {
        $effects = new Effects();
        self::assertFalse($effects->isVerified());
        $effects->assertNone();
        self::assertTrue($effects->isVerified());
        $effects->clear();
        self::assertTrue($effects->isVerified(), 'clear() keeps the flag');

        $failing = new Effects();
        try {
            $failing->verify();
        } catch (Failure) {
        }
        self::assertTrue($failing->isVerified(), 'a failing verify() still sets the flag');
    }
}
