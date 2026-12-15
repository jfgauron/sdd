// End-to-end tests of the runner on test/calc.spec.yaml (read through `sdd export`, so
// the sdd CLI must be installed). Same scenarios as the Rust runtime's tests.
import assert from "node:assert/strict";
import { dirname } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { Effects, Runner, compare } from "../index.js";

const root = dirname(dirname(fileURLToPath(import.meta.url)));

class CodedError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

function add(a, b, events, role) {
  if (role !== "user") throw new CodedError("FORBIDDEN");
  if (a >= 1000 || b >= 1000) throw new CodedError("TOO_BIG");
  events?.event("Added");
  return a + b;
}

function sign(n) {
  if (n >= 1000) throw new CodedError("TOO_BIG");
  return n < 0 ? "negative" : n === 0 ? "zero" : "positive";
}

const door = (allowSame = false) => ({
  start: (state) => ({ state }),
  apply(entity, target) {
    if (entity.state === target && !allowSame) throw new Error("already there");
    entity.state = target;
  },
  stateOf: (entity) => entity.state,
});

const parts = {
  rule: (r) => r.rule("BR-001", ({ n }) => ({ sign: sign(n) })),
  door: (r) => r.stateMachine("door", door()),
  perf: (r) => r.performance("add", () => () => add(1, 2, null, "user")),
  authz: (r) => r.authorization("add", (role, effects) => add(1, 2, effects, role)),
  test: (r) =>
    r.test("FR-001", "add_numbers", (ctx) => {
      const sum = ctx.contract("add").call({ a: 1, b: 2 }, (i) => add(i.a, i.b, ctx.effects, "user"));
      assert.equal(sum, 3);
      ctx.effects.verify();
    }),
  audit: (r) =>
    r.test("FR-002", "add_and_audit", (ctx) => {
      add(1, 2, ctx.effects, "user");
      add(3, 4, ctx.effects, "user");
      ctx.effects.call("audit", "log");
      ctx.effects.verify();
    }),
  quiet: (r) => r.test("FR-003", "add_quietly", () => assert.equal(add(1, 2, null, "user"), 3)),
};

function runner(...without) {
  let r = new Runner({ specs: ["test"], strict: true, perfRuns: 5, root });
  for (const [name, add] of Object.entries(parts)) if (!without.includes(name)) r = add(r);
  return r;
}

function failure(report, name) {
  const outcome = report.outcomes[name];
  assert.equal(outcome?.status, "failed", `expected ${name} to fail, got ${JSON.stringify(outcome)}`);
  return outcome.message;
}

test("everything passes and is covered", async () => {
  const report = await runner().execute();
  assert.equal(report.testsFailed, false, JSON.stringify(report.outcomes, null, 2));
  assert.equal(report.strictFailed, false);
  assert.equal(report.coverage.length, 7);
  assert.ok(report.coverage.every((l) => l.status === "passed"), JSON.stringify(report.coverage));
  // 3 tests + 4 rows + 2 states + 1 performance + 2 authorization cells
  assert.equal(Object.keys(report.outcomes).length, 12);
});

test("wrong rule output is reported", async () => {
  const r = runner("rule").rule("BR-001", ({ n }) => ({ sign: n === 0 ? "positive" : sign(n) }));
  const message = failure(await r.execute(), "calc::BR-001[2]");
  assert.match(message, /BR-001 row 2 \(n=0\)/);
  assert.match(message, /sign: expected "zero", got "positive"/);
});

test("rule row expecting an error", async () => {
  const r = runner("rule").rule("BR-001", () => ({ sign: "positive" }));
  assert.match(failure(await r.execute(), "calc::BR-001[4]"), /expected ERR-001, but it returned/);
});

test("forbidden transition accepted fails", async () => {
  const r = runner("door").stateMachine("door", door(true));
  assert.match(failure(await r.execute(), "calc::door[closed]"), /closed -> closed is forbidden but was accepted/);
});

test("undeclared side effect fails", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    ctx.effects.event("Added");
    ctx.effects.event("Oops");
    ctx.effects.verify();
  });
  assert.match(failure(await r.execute(), "add"), /undeclared event `Oops`/);
});

test("contract input is validated", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    ctx.contract("add").call({ a: 1, b: "2" }, () => 3);
  });
  const message = failure(await r.execute(), "add");
  assert.match(message, /add input violates its schema/);
  assert.match(message, /b: /);
});

test("contract output is validated (async)", async () => {
  const r = runner("test").test("FR-001", "add", async (ctx) => {
    await ctx.contract("add").call({ a: 1, b: 2 }, async () => "three");
  });
  assert.match(failure(await r.execute(), "add"), /add output violates its schema/);
});

test("undeclared error fails", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    ctx.contract("add").call({ a: 1, b: 2 }, () => {
      throw new CodedError("UNUSED");
    });
  });
  assert.match(failure(await r.execute(), "add"), /which the contract does not declare in raises/);
});

test("expected error helper", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    const guard = ctx.contract("add");
    guard.expectError("ERR-001", { a: 1000, b: 1 }, (i) => add(i.a, i.b, null, "user"));
    guard.expectError("ERR-001", { a: 1, b: 1 }, (i) => add(i.a, i.b, null, "user"));
  });
  assert.match(failure(await r.execute(), "add"), /expected ERR-001 \(TOO_BIG\), but `add` succeeded/);
});

test("forbidden role that gets through fails", async () => {
  const r = runner("authz").authorization("add", (_role, effects) => add(1, 2, effects, "user"));
  assert.match(
    failure(await r.execute(), "calc::add[as-guest]"),
    /role `guest` may not call `add`, but the call succeeded \(expected ERR-003 \(FORBIDDEN\)\)/,
  );
});

test("refused call with side effects fails", async () => {
  const r = runner("authz").authorization("add", (role, effects) => {
    effects.event("Audit");
    return add(1, 2, null, role);
  });
  const message = failure(await r.execute(), "calc::add[as-guest]");
  assert.match(message, /refused call had side effects/);
  assert.match(message, /undeclared event `Audit`/);
});

test("unknown test id is a configuration error", async () => {
  const r = runner().test("FR-042", "nope", () => {});
  await assert.rejects(r.execute(), /unknown spec item 'FR-042'/);
});

test("binding for an unknown rule is a configuration error", async () => {
  await assert.rejects(runner().rule("BR-009", () => ({})).execute(), /\.rule\("BR-009"\)/);
});

test("missing requirement test fails strict mode", async () => {
  const report = await runner("test").execute();
  assert.equal(report.testsFailed, false);
  assert.equal(report.strictFailed, true);
  assert.equal(report.coverage.find((l) => l.item.startsWith("FR-001")).status, "missing");
});

test("strict mode is not enforced on filtered runs", async () => {
  const report = await runner("test").execute({ filter: "BR-001" });
  assert.equal(report.strictFailed, false);
});

test("missing binding is skipped and reported", async () => {
  const report = await runner("door").execute();
  assert.equal(report.outcomes["calc::door[open]"].status, "skipped");
  const line = report.coverage.find((l) => l.item === "state machine `door`");
  assert.equal(line.status, "skipped");
  assert.match(line.detail, /\.stateMachine\("door", \.\.\.\)/);
  assert.equal(report.strictFailed, true);
});

test("effects compare messages", () => {
  const effects = new Effects();
  effects.db("orders", 2);
  effects.db("audit", 1);
  effects.call("mailer", "send");
  effects.cacheInvalidated("cart:1");
  effects.cacheInvalidated("session:1");
  const problems = compare(
    {
      db: { orders: 1, carts: "emptied" },
      events: [{ name: "OrderPlaced", count: 1 }],
      external_calls: [{ service: "inventory", operation: "reserve", count: 1 }],
      cache_invalidated: ["cart:{customer_id}"],
    },
    effects.recorded(),
  );
  for (const wanted of [
    "`orders`: expected +1 rows, recorded +2",
    "expected a change to `carts` (emptied), none recorded",
    "undeclared change to `audit`: 1",
    "expected event `OrderPlaced`, not emitted",
    "expected external call `inventory.reserve`, not made",
    "undeclared external call `mailer.send`",
    "undeclared cache invalidation `session:1`",
  ]) {
    assert.ok(problems.includes(wanted), `missing ${wanted} in ${JSON.stringify(problems)}`);
  }
});

test("effects compare counts", () => {
  const effects = new Effects();
  for (const name of ["Placed", "Placed", "Placed", "Shipped", "Logged", "Logged", "Extra", "Extra"]) {
    effects.event(name);
  }
  for (const [service, operation] of [
    ["mailer", "send"],
    ["mailer", "send"],
    ["bank", "charge"],
    ["zeta", "ping"],
    ["alpha", "ping"],
    ["alpha", "ping"],
  ]) {
    effects.call(service, operation);
  }
  const problems = compare(
    {
      events: [
        { name: "Shipped", count: 2 },
        { name: "Placed", count: 2 },
        { name: "Logged", count: null },
        { name: "Missing", count: null },
      ],
      external_calls: [
        { service: "mailer", operation: "send", count: 1 },
        { service: "bank", operation: "charge", count: null },
        { service: "bank", operation: "refund", count: 1 },
      ],
    },
    effects.recorded(),
  );
  assert.deepEqual(problems, [
    "event `Shipped`: expected 2, emitted 1",
    "event `Placed`: expected 2, emitted 3",
    "expected event `Missing`, not emitted",
    "undeclared event `Extra`",
    "expected external call `bank.refund`, not made",
    "external call `mailer.send`: expected 1, made 2",
    "undeclared external call `alpha.ping`",
    "undeclared external call `zeta.ping`",
  ]);
});

test("an event declared by name is expected exactly once", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    add(1, 2, ctx.effects, "user");
    add(1, 2, ctx.effects, "user");
    ctx.effects.verify();
  });
  assert.equal(
    failure(await r.execute(), "add"),
    "side effects do not match FR-001:\n  - event `Added`: expected 1, emitted 2",
  );
});

test("count any accepts several, a call count is exact", async () => {
  const r = runner("audit").test("FR-002", "audit", (ctx) => {
    add(1, 2, ctx.effects, "user");
    add(1, 2, ctx.effects, "user");
    add(1, 2, ctx.effects, "user");
    ctx.effects.call("audit", "log");
    ctx.effects.call("audit", "log");
    ctx.effects.verify();
  });
  assert.equal(
    failure(await r.execute(), "audit"),
    "side effects do not match FR-002:\n  - external call `audit.log`: expected 1, made 2",
  );
});

test("a requirement test that does not verify passes when its effects match", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    assert.equal(add(1, 2, ctx.effects, "user"), 3);
  });
  const report = await r.execute();
  assert.equal(report.outcomes.add.status, "passed", JSON.stringify(report.outcomes.add));
});

test("a requirement test that does not verify fails when its effects do not match", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    ctx.effects.event("Oops");
  });
  assert.equal(
    failure(await r.execute(), "add"),
    "side effects do not match FR-001 (checked after the test, which did not call verify() or assertNone()):\n" +
      "  - expected event `Added`, not emitted\n" +
      "  - undeclared event `Oops`",
  );
});

test("the automatic check follows registration order and skips requirements without side effects", async () => {
  const r = runner("test").test(["FR-003", "FR-002", "FR-001"], "add", (ctx) => {
    add(1, 2, ctx.effects, "user");
  });
  assert.equal(
    failure(await r.execute(), "add"),
    "side effects do not match FR-002 (checked after the test, which did not call verify() or assertNone()):\n" +
      "  - expected external call `audit.log`, not made",
  );
});

test("assertNone replaces the automatic check", async () => {
  const r = runner("test").test("FR-001", "refused", (ctx) => {
    ctx.contract("add").expectError("ERR-001", { a: 1000, b: 1 }, (i) => add(i.a, i.b, ctx.effects, "user"));
    ctx.effects.assertNone();
    ctx.effects.clear();
  });
  const report = await r.execute();
  assert.equal(report.outcomes.refused.status, "passed", JSON.stringify(report.outcomes.refused));
});

test("assertNone fails when something was recorded", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    add(1, 2, ctx.effects, "user");
    ctx.effects.assertNone();
  });
  assert.equal(failure(await r.execute(), "add"), "expected no side effects:\n  - undeclared event `Added`");
});

test("a failing test keeps its own failure", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    ctx.effects.event("Oops");
    assert.equal(add(1, 2, ctx.effects, "user"), 4);
  });
  const message = failure(await r.execute(), "add");
  assert.match(message, /Expected values to be strictly equal/);
  assert.doesNotMatch(message, /checked after the test/);
});

test("a requirement without side effects gets no automatic check", async () => {
  const r = runner("quiet").test("FR-003", "quiet", (ctx) => {
    add(1, 2, ctx.effects, "user");
    ctx.effects.call("anything", "goes");
  });
  const report = await r.execute();
  assert.equal(report.outcomes.quiet.status, "passed", JSON.stringify(report.outcomes.quiet));
});

test("spec document version 1 is rejected", async () => {
  const r = new Runner({ ir: { sdd_ir: 1, specs: [] } });
  await assert.rejects(r.execute(), /spec document version 1 is not supported \(expected 2\)/);
});
