// End-to-end tests of the runner on test/calc.spec.yaml (read through `sdd export`, so
// the sdd CLI must be installed). Run them with `sdd test -- npm test`.
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, describe, test } from "node:test";
import { fileURLToPath } from "node:url";

import { Runner } from "../index.js";

const root = dirname(dirname(fileURLToPath(import.meta.url)));

class CodedError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

const base = mkdtempSync(join(tmpdir(), "sdd-"));
after(() => rmSync(base, { recursive: true }));
const tempDir = () => mkdtempSync(join(base, "t-"));
const write = (directory, name) => writeFileSync(join(directory, name), "x");

/** Writes added.log in `directory`, if there is one. */
function add(a, b, directory, role = "user") {
  if (role !== "user") throw new CodedError("FORBIDDEN");
  if (a >= 1000 || b >= 1000) throw new CodedError("TOO_BIG");
  if (directory) write(directory, "added.log");
  return a + b;
}

/** Call `fn(directory)` through the contract of `add`, in a new directory. */
function addAs(ctx, fn, input = { a: 1, b: 2 }) {
  const directory = tempDir();
  return ctx.contract("add", { directory }).call(input, () => fn(directory));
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
  perf: (r) => r.performance("add", () => () => add(1, 2)),
  authz: (r) => r.authorization("add", (role, ctx) => addAs(ctx, (directory) => add(1, 2, directory, role))),
  test: (r) =>
    r.test("FR-001", "add_numbers", (ctx) => {
      assert.equal(addAs(ctx, (directory) => add(1, 2, directory)), 3);
    }),
};

function runner(...without) {
  let r = new Runner({ specs: ["test/calc.spec.yaml"], strict: true, perfRuns: 5, root });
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
  assert.equal(report.coverage.length, 5);
  assert.ok(report.coverage.every((l) => l.status === "passed"), JSON.stringify(report.coverage));
  // 1 test + 4 rows + 2 states + 1 performance + 2 authorization cells
  assert.equal(Object.keys(report.outcomes).length, 10);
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
    addAs(ctx, (directory) => {
      write(directory, "oops");
      return add(1, 2, directory);
    });
  });
  assert.equal(
    failure(await r.execute(), "add"),
    "side effects do not match FR-001:\n  - undeclared created file `oops`",
  );
});

test("a side effect that does not happen fails", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => addAs(ctx, () => 3));
  assert.match(failure(await r.execute(), "add"), /expected created file `added\.log`, none/);
});

test("the side effects of an async function are seen until it ends", async () => {
  const r = runner("test").test("FR-001", "add", async (ctx) => {
    await addAs(ctx, async (directory) => {
      await new Promise((done) => setTimeout(done, 50));
      write(directory, "oops");
      return add(1, 2, directory);
    });
  });
  assert.match(failure(await r.execute(), "add"), /undeclared created file `oops`/);
});

test("a call that the test does not wait for fails, and the next tests run", async () => {
  let finish;
  const r = runner("test")
    .test("FR-001", "add", (ctx) => {
      addAs(ctx, async (directory) => {
        await new Promise((done) => (finish = done));
        return add(1, 2, directory);
      });
    })
    .test("FR-001", "next", (ctx) => {
      finish();
      addAs(ctx, (directory) => add(1, 2, directory));
    });
  const report = await r.execute();
  assert.equal(failure(report, "add"), "`add` was used, but the test ended before it did: add `await`");
  assert.equal(report.outcomes.next.status, "passed", JSON.stringify(report.outcomes.next));
});

test("without a session, side effects are unproven", async () => {
  const session = process.env.SDD_SESSION;
  delete process.env.SDD_SESSION;
  let report;
  try {
    report = await runner().execute();
  } finally {
    if (session !== undefined) process.env.SDD_SESSION = session;
  }
  assert.equal(report.testsFailed, false, JSON.stringify(report.outcomes));
  assert.equal(report.strictFailed, true);
  assert.equal(report.coverage[0].status, "unproven");
  assert.match(report.coverage[0].detail, /`sdd test`/);
});

test("runs at the same time are seen apart", async () => {
  const reports = await Promise.all(Array.from({ length: 4 }, () => runner().execute()));
  for (const report of reports) assert.equal(report.strictFailed || report.testsFailed, false, JSON.stringify(report));
});

// Strict mode fails this file if something is not covered.
describe("a concurrent suite", { concurrency: true }, async () => {
  const r = runner();
  for (let n = 0; n < 8; n++) {
    r.test("FR-001", `parallel_${n}`, async (ctx) => {
      await addAs(ctx, async (directory) => {
        await new Promise((done) => setTimeout(done, 5));
        return add(1, 2, directory);
      });
    });
  }
  await r.run();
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
    guard.expectError("ERR-001", { a: 1000, b: 1 }, (i) => add(i.a, i.b));
    guard.expectError("ERR-001", { a: 1, b: 1 }, (i) => add(i.a, i.b));
  });
  assert.match(failure(await r.execute(), "add"), /expected ERR-001 \(TOO_BIG\), but `add` succeeded/);
});

test("forbidden role that gets through fails", async () => {
  const r = runner("authz").authorization("add", (_role, ctx) => addAs(ctx, (directory) => add(1, 2, directory)));
  assert.match(
    failure(await r.execute(), "calc::add[as-guest]"),
    /role `guest` may not call `add`, but the call succeeded \(expected ERR-003 \(FORBIDDEN\)\)/,
  );
});

test("refused call with side effects fails", async () => {
  const r = runner("authz").authorization("add", (role, ctx) =>
    addAs(ctx, (directory) => {
      write(directory, "audit");
      return add(1, 2, directory, role);
    }),
  );
  const message = failure(await r.execute(), "calc::add[as-guest]");
  assert.match(message, /refused call had side effects/);
  assert.match(message, /undeclared created file `audit`/);
});

test("refused call that nobody saw fails", async () => {
  const r = runner("authz").authorization("add", (role) => add(1, 2, null, role));
  assert.match(failure(await r.execute(), "calc::add[as-guest]"), /nobody saw what the refused call of `add` did/);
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

test("a failing test keeps its own failure", async () => {
  const r = runner("test").test("FR-001", "add", (ctx) => {
    assert.equal(addAs(ctx, () => 3), 4);
  });
  const message = failure(await r.execute(), "add");
  assert.match(message, /Expected values to be strictly equal/);
  assert.doesNotMatch(message, /side effects/);
});

test("spec document version 1 is rejected", async () => {
  const r = new Runner({ ir: { sdd_ir: 1, specs: [] } });
  await assert.rejects(r.execute(), /spec document version 1 is not supported \(expected 4\)/);
});
