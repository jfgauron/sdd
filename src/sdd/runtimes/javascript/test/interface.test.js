// Tests of the interface guard on test/interfaces: a command, an event and a file.
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

import { Runner } from "../index.js";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const here = { directory: "test/interfaces" };

const tool = () => new Runner({ specs: ["test/interfaces"], strict: true, root });

const withRoles = (runner) =>
  runner.authorization("greet", (role, ctx) =>
    ctx.interface("greet", { ...here, environment: { ROLE: role } }).use({ name: "Ada" }),
  );

const withGreetings = (runner) =>
  runner.rule("BR-001", async ({ name }, ctx) => {
    const seen = await ctx.interface("greet", here).use({ name }).expect(0);
    return { printed: seen.observation.stdout.trim() };
  });

async function greets(ctx) {
  const greet = ctx.interface("greet", here);
  const seen = await greet.use({ name: "Ada", environment: { GREETING: "Hi" } }).expect(0);
  assert.equal(seen.observation.stdout, "Hi, Ada!\n");
  assert.equal(seen.exception, null);
  const refused = await greet.use({ name: "bad" }).expect("ERR-001");
  assert.equal(refused.exception.code, "BAD_WORD");
  const unused = await greet.use();
  unused.expect(2);
}

const base = await mkdtemp(join(tmpdir(), "sdd-"));
after(() => rm(base, { recursive: true }));
const tempDir = () => mkdtemp(join(base, "t-"));

/** Keep a log, in the new directory that sdd makes for the test. */
const logs = (log) => async (ctx) => {
  await ctx.interface("greet").use({ name: "Ada", environment: { LOG: log } }).expect(0);
};

async function takesWords(ctx) {
  const directory = await tempDir();
  const said = ctx.interface("word_said", {
    directory,
    receive: async ({ payload: { word } }) => {
      if (typeof word !== "string" || word === "bad") {
        throw Object.assign(new Error("refused"), { code: "BAD_WORD" });
      }
      await writeFile(join(directory, "words.json"), JSON.stringify([word]));
    },
  });
  await said.use({ payload: { word: "hi" } }).expect("accepted");
  for (const word of ["bad", 3]) await said.use({ payload: { word } }).expect("ERR-001");
  await ctx.interface("word_list", { directory }).use().expect("written");
}

test("interfaces are used and covered", async () => {
  const report = await withGreetings(withRoles(tool()))
    .test("FR-001", "greets", greets)
    .test("FR-002", "takes_words", takesWords)
    .test("FR-003", "logs", logs("1"))
    .execute();
  assert.equal(report.testsFailed, false, JSON.stringify(report.outcomes, null, 2));
  assert.equal(report.coverage.length, 11);
  assert.equal(report.strictFailed, false, JSON.stringify(report.coverage, null, 2));
});

test("outcomes that no passing test saw are missing", async () => {
  const report = await withRoles(tool())
    .test("FR-001", "around", () => {})
    .test("FR-002", "fails", (ctx) => ctx.interface("greet", here).use().expect(0))
    .execute();
  assert.match(report.outcomes.fails.message, /`greet`: expected 0, got outcome 2: \{/);
  const lines = Object.fromEntries(report.coverage.map((l) => [l.item, [l.status, l.detail]]));
  assert.deepEqual(lines["FR-001 Greet someone"], ["unproven", "no passing test of it used `greet` through sdd"]);
  assert.deepEqual(lines["outcome 2 of `greet`"], ["missing", "no passing test saw it"]);
  assert.deepEqual(lines["outcome 0 of `greet`"], ["passed", "1 test(s)"]);
});

test("an authorization binding can throw the error", async () => {
  const runner = tool().authorization("greet", async (role, ctx) => {
    const { exception } = await ctx.interface("greet", { ...here, environment: { ROLE: role } }).use({ name: "Ada" });
    if (exception) throw exception;
  });
  const { outcomes } = await runner.execute();
  assert.equal(outcomes["tool::greet[as-user]"].status, "passed");
  assert.equal(outcomes["tool::greet[as-guest]"].status, "passed");
});

for (const [name, broken, told] of [
  [
    "undeclared outcome",
    (ctx) => ctx.interface("greet", here).use({ name: "crash" }),
    /gave the outcome 3, which the contract does not declare/,
  ],
  [
    "not as declared",
    (ctx) => ctx.interface("greet", here).use({ name: "Ada", environment: { GREETING: "hi" } }),
    /stdout does not match/,
  ],
  [
    "a problem that the test ignores",
    async (ctx) => {
      await ctx.interface("greet", here).use({ name: "crash" }).catch(() => {});
    },
    /gave the outcome 3, which the contract does not declare/,
  ],
  [
    "a use that the test does not wait for",
    (ctx) => {
      ctx.interface("greet", here).use({ name: "Ada" }).expect(0);
    },
    /^`greet` was used, but the test ended before it did: add `await`$/,
  ],
  ["as a function", (ctx) => ctx.contract("greet"), /is a cli interface/],
  ["no receiver", (ctx) => ctx.interface("word_said").use(), /receive/],
  [
    "an error without a code",
    (ctx) => ctx.interface("word_said", { receive: () => { throw new Error("oops"); } }).use({ payload: { word: "hi" } }),
    /failed with Error: oops .* not in the spec's error catalog/,
  ],
]) {
  test(`an interface that breaks its contract: ${name}`, async () => {
    const report = await tool().test("FR-001", "broken", broken).execute();
    assert.equal(report.outcomes.broken.status, "failed");
    assert.match(report.outcomes.broken.message, told);
  });
}

/** A spec document with one contract, `go`. */
const document = (contract, rest) => ({
  sdd_ir: 4,
  specs: [
    {
      source: "x",
      spec: {
        feature: "x",
        title: "X",
        requirements: {},
        contracts: { go: { kind: "cli", mode: "exchange", outcomes: [], raises: [], input: {}, ...contract } },
        security: { authz: {}, denied_error: null },
        ...rest,
      },
    },
  ],
});

test("a failure of the guard is not a denial", async () => {
  const security = { authz: { guest: [] }, denied_error: null };
  const runner = new Runner({ ir: document({ roles: true }, { security }) });
  runner.authorization("go", (_role, ctx) => ctx.interface("go", { receive: () => {} }).use());
  const { outcomes } = await runner.execute();
  assert.equal(outcomes["x::go[as-guest]"].status, "failed");
});

test("a refused call that changes a file fails", async () => {
  const runner = tool().authorization("greet", async (_role, ctx) => {
    await ctx.interface("greet").use({ name: "Ada", environment: { LOG: "1" } });
    throw Object.assign(new Error("refused"), { code: "NOT_ALLOWED" });
  });
  const { outcomes } = await runner.execute();
  assert.match(
    outcomes["tool::greet[as-guest]"].message,
    /the refused call had side effects:\n  - undeclared created file `log\/Ada\.txt`/,
  );
});

for (const [told, body] of [
  ["expected created file `log/*.txt`, none", logs("")],
  [
    "`greet` was used, but its outcome was never checked: add .expect(...)",
    async (ctx) => {
      await ctx.interface("greet").use({ name: "Ada", environment: { LOG: "1" } });
    },
  ],
]) {
  test(`side effects of an interface: ${told}`, async () => {
    const { outcomes } = await withRoles(tool()).test("FR-003", "logs", body).execute();
    assert.equal(outcomes.logs.status, "failed");
    assert.ok(outcomes.logs.message.includes(told), outcomes.logs.message);
  });
}

test("a service that the wiring does not have", async () => {
  const { outcomes } = await tool()
    .test("FR-001", "service", (ctx) => ctx.service("printer").address())
    .execute();
  assert.equal(outcomes.service.status, "failed");
  assert.match(outcomes.service.message, /printer/);
});

test("the server can run in the process of the test", async () => {
  const server = createServer((_request, response) => {
    response.setHeader("content-type", "application/json");
    response.end("{}");
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  try {
    const baseUrl = `http://127.0.0.1:${server.address().port}`;
    const { outcomes, coverage } = await new Runner({ specs: ["test/web.spec.yaml"], root })
      .test("FR-001", "ping", async (ctx) => {
        await ctx.interface("ping", { baseUrl }).use({}).expect(200);
      })
      .execute();
    assert.deepEqual(outcomes, { ping: { status: "passed" } });
    assert.equal(coverage[0].status, "unproven", "sdd did not start this server");
  } finally {
    server.close();
  }
});
