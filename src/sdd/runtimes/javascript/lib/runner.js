import { execFileSync } from "node:child_process";
import { performance as clock } from "node:perf_hooks";

import { ContractGuard, errorIdFor } from "./contract.js";
import { Failure, describe, errorCode } from "./failure.js";
import { Answer, InterfaceGuard } from "./interface.js";
import { Service, Talk, notSeen, sddBin } from "./session.js";

export const IR_VERSION = 4;

const SECTIONS = ["requirements", "contracts", "rules", "states", "errors"];

/** Command-line flags that run only some tests: strict mode is then not enforced. */
const FILTER_FLAGS = ["--test-name-pattern", "--test-skip-pattern", "--test-only"];

/** Loaded specs, with ID lookup across them. */
class Index {
  constructor(ir) {
    this.specs = ir.specs.map((entry) => entry.spec);
  }

  #ids(spec) {
    return SECTIONS.flatMap((section) => Object.keys(spec[section] ?? {}));
  }

  /** `"FR-001"` (unique across specs) or `"feature:FR-001"` -> [spec, id]. */
  resolve(ref) {
    const colon = ref.indexOf(":");
    if (colon >= 0) {
      const [feature, id] = [ref.slice(0, colon), ref.slice(colon + 1)];
      const spec = this.specs.find((s) => s.feature === feature && this.#ids(s).includes(id));
      if (!spec) throw new Failure(`unknown spec item '${ref}'`);
      return [spec, id];
    }
    const matches = this.specs.filter((s) => this.#ids(s).includes(ref));
    if (matches.length === 0) throw new Failure(`unknown spec item '${ref}'`);
    if (matches.length > 1) throw new Failure(`'${ref}' is ambiguous; write it as 'feature:${ref}'`);
    return [matches[0], ref];
  }

  /** Resolve and require the item to be in `section`; `prefer` breaks ties toward a spec. */
  resolveIn(ref, section, prefer = null) {
    if (prefer && !ref.includes(":") && prefer[section]?.[ref] !== undefined) return [prefer, ref];
    if (section === "performance") {
      const colon = ref.indexOf(":");
      const [feature, id] = colon >= 0 ? [ref.slice(0, colon), ref.slice(colon + 1)] : [null, ref];
      const matches = this.specs.filter(
        (s) => (feature === null || s.feature === feature) && s.performance?.[id] !== undefined,
      );
      if (matches.length === 1) return [matches[0], id];
      if (matches.length > 1) throw new Failure(`'${ref}' is ambiguous; write it as 'feature:${ref}'`);
      throw new Failure(`'${ref}' is not in performance`);
    }
    const [spec, id] = this.resolve(ref);
    if (spec[section]?.[id] === undefined) throw new Failure(`'${ref}' is not in ${section}`);
    return [spec, id];
  }
}

function loadIr(paths, root) {
  const bin = sddBin();
  let output;
  try {
    output = execFileSync(bin, ["export", ...paths], {
      cwd: root,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
      maxBuffer: 256 * 1024 * 1024,
    });
  } catch (error) {
    if (error.code === "ENOENT") {
      throw new Error(
        `cannot run \`${bin} export\`: ${error.message}. Install the sdd CLI (pip install ./vendor/sdd) or set SDD_BIN.`,
      );
    }
    throw new Error(`\`${bin} export ${paths.join(" ")}\` failed:\n${String(error.stderr).trim()}`);
  }
  return JSON.parse(output);
}

const missingBinding = (method, name) => `no binding: register one with .${method}(${JSON.stringify(name)}, ...)`;

function hint([, kind, name]) {
  switch (kind) {
    case "requirement":
      return `no test registered with .test(${JSON.stringify(name)}, ...)`;
    case "outcome":
      return "no passing test saw it";
    case "rule":
      return missingBinding("rule", name);
    case "state":
      return missingBinding("stateMachine", name);
    case "authorization":
      return missingBinding("authorization", name);
    default:
      return missingBinding("performance", name);
  }
}

/** The contracts that the authorization matrix applies to. */
const roleContracts = (spec) =>
  Object.keys(spec.contracts ?? {}).filter((name) => spec.contracts[name].roles);

function coverageKeys(index) {
  const keys = [];
  for (const spec of index.specs) {
    const f = spec.feature;
    for (const id of Object.keys(spec.requirements ?? {})) keys.push([f, "requirement", id]);
    for (const [id, contract] of Object.entries(spec.contracts ?? {})) {
      for (const outcome of contract.outcomes) keys.push([f, "outcome", `${id}.${outcome}`]);
    }
    for (const id of Object.keys(spec.rules ?? {})) keys.push([f, "rule", id]);
    for (const id of Object.keys(spec.states ?? {})) keys.push([f, "state", id]);
    for (const id of Object.keys(spec.performance ?? {})) keys.push([f, "performance", id]);
    if (Object.keys(spec.security?.authz ?? {}).length) {
      for (const id of roleContracts(spec)) keys.push([f, "authorization", id]);
    }
  }
  return keys;
}

function label(index, [feature, kind, name]) {
  const spec = index.specs.find((s) => s.feature === feature);
  switch (kind) {
    case "requirement":
      return `${name} ${spec.requirements[name].title}`;
    case "outcome": {
      const dot = name.indexOf(".");
      return `outcome ${name.slice(dot + 1)} of \`${name.slice(0, dot)}\``;
    }
    case "rule":
      return `${name} ${spec.rules[name].title}`;
    case "state":
      return `state machine \`${name}\``;
    case "authorization":
      return `authorization for \`${name}\``;
    default:
      return `performance budget \`${name}\``;
  }
}

const sameKey = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];

function coverageKind(spec, id) {
  if (spec.requirements?.[id]) return "requirement";
  if (spec.rules?.[id]) return "rule";
  if (spec.states?.[id]) return "state";
  return null;
}

let last = Promise.resolve();

/**
 * Run `body` after all others of this process: sdd cannot tell apart two functions that run
 * at the same time in one process.
 */
function alone(body) {
  const result = last.then(body);
  last = result.catch(() => {});
  return result;
}

/** Builds and runs the spec tests. */
export class Runner {
  #specPaths = ["spec"];
  #strict = false;
  #perfRuns = 30;
  #root = process.cwd();
  #ir = null;
  #rules = [];
  #states = [];
  #performance = [];
  #authorization = [];
  #tests = [];
  #index = null;
  /** Each use of a contract: "test\0feature\0contract\0outcome" (no outcome for a function). */
  #uses = new Set();
  /** What sdd saw: "test\0feature:requirement", and why for the others. */
  #proven = new Set();
  #unproven = new Map();

  /** @param {{specs?: string[], strict?: boolean, perfRuns?: number, root?: string, ir?: object}} [options] */
  constructor(options = {}) {
    if (options.specs) this.#specPaths = [...options.specs];
    if (options.strict !== undefined) this.#strict = options.strict;
    if (options.perfRuns !== undefined) this.#perfRuns = Math.max(1, options.perfRuns);
    if (options.root) this.#root = options.root;
    if (options.ir) this.#ir = options.ir;
  }

  /** Bind a business rule: `fn(inputs, ctx)` returns the row's outputs or throws its error. */
  rule(id, fn) {
    this.#rules.push([id, fn]);
    return this;
  }

  /** Bind a state machine: `{start(state, ctx), apply(entity, target, ctx), stateOf(entity, ctx)}`. */
  stateMachine(name, machine) {
    this.#states.push([name, machine]);
    return this;
  }

  /** Bind a performance budget: `factory(ctx)` does the setup and returns the code to time. */
  performance(contract, factory) {
    this.#performance.push([contract, factory]);
    return this;
  }

  /**
   * Bind the authorization matrix for a contract: `fn(role, ctx)` uses it as `role`
   * with otherwise valid inputs. Use the contract through `ctx`: a refused call must have
   * no side effects.
   */
  authorization(contract, fn) {
    this.#authorization.push([contract, fn]);
    return this;
  }

  /** What a test or a binding gets. `home` is the spec where names are looked up first. */
  #context(talk, home) {
    const used = (spec, contract) => (outcome = "") =>
      this.#uses.add([talk.test, spec.feature, contract, outcome].join("\0"));
    return {
      contract: (name, options = {}) => {
        const [spec, id] = this.#index.resolveIn(name, "contracts", home);
        return new ContractGuard(spec, id, options, used(spec, id), talk);
      },
      interface: (name, options = {}) => {
        const [spec, id] = this.#index.resolveIn(name, "contracts", home);
        if (spec.contracts[id].mode === "call") {
          throw new Failure(`contract \`${id}\` is a function: use contract(${JSON.stringify(id)})`);
        }
        return new InterfaceGuard(spec, id, options, used(spec, id), talk);
      },
      service: (name) => new Service(name, talk),
    };
  }

  /** Run one test, then ask sdd what it saw. */
  #try(trial) {
    return alone(async () => {
      const specs = { paths: this.#specPaths, root: this.#root };
      const talk = new Talk(trial.name, specs, trial.requirements);
      try {
        await trial.body(this.#context(talk, trial.home), talk);
      } catch (error) {
        await talk.finish().catch(() => {}); // the test keeps its own failure
        throw error;
      }
      const { problems, proven, unproven } = await talk.finish();
      for (const requirement of proven) this.#proven.add(`${trial.name}\0${requirement}`);
      for (const [requirement, why] of Object.entries(unproven)) {
        this.#unproven.set(`${trial.name}\0${requirement}`, why);
      }
      if (problems.length) throw new Failure(problems.join("\n"));
    });
  }

  /** Register a test verifying one or more spec items (`"FR-001"` or `["FR-001", "FR-002"]`). */
  test(ids, name, fn) {
    this.#tests.push([Array.isArray(ids) ? ids : [ids], name, fn]);
    return this;
  }

  /** The tests to run: [{name, home, keys, requirements?, body?, skip?}]. Throws on configuration errors. */
  plan() {
    const ir = this.#ir ?? loadIr(this.#specPaths, this.#root);
    if (ir.sdd_ir !== IR_VERSION) {
      throw new Error(
        `spec document version ${ir.sdd_ir} is not supported (expected ${IR_VERSION}); use the sdd CLI that matches this runtime`,
      );
    }
    const index = new Index(ir);
    this.#index = index;
    this.#uses.clear();
    this.#proven.clear();
    this.#unproven.clear();
    const problems = [];
    const bind = (entries, section, method) => {
      const bound = new Map();
      for (const [ref, fn] of entries) {
        try {
          const [spec, id] = index.resolveIn(ref, section);
          bound.set(`${spec.feature}\0${id}`, fn);
        } catch (error) {
          problems.push(`.${method}(${JSON.stringify(ref)}): ${error.message}`);
        }
      }
      return bound;
    };
    const rules = bind(this.#rules, "rules", "rule");
    const states = bind(this.#states, "states", "stateMachine");
    const perf = bind(this.#performance, "performance", "performance");
    const authz = bind(this.#authorization, "contracts", "authorization");

    const trials = [];
    for (const spec of index.specs) {
      const f = spec.feature;
      for (const [ruleId, rule] of Object.entries(spec.rules ?? {})) {
        const fn = rules.get(`${f}\0${ruleId}`);
        rule.decision_table.forEach((_, i) => {
          trials.push({
            name: `${f}::${ruleId}[${i + 1}]`,
            home: spec,
            keys: [[f, "rule", ruleId]],
            body: fn && ((ctx) => checkRuleRow(spec, ruleId, i + 1, fn, ctx)),
            skip: missingBinding("rule", ruleId),
          });
        });
      }
      for (const [machineName, machine] of Object.entries(spec.states ?? {})) {
        const binding = states.get(`${f}\0${machineName}`);
        for (const source of Object.keys(machine.transitions)) {
          trials.push({
            name: `${f}::${machineName}[${source}]`,
            home: spec,
            keys: [[f, "state", machineName]],
            body: binding && ((ctx) => checkState(binding, machineName, machine, source, ctx)),
            skip: missingBinding("stateMachine", machineName),
          });
        }
      }
      for (const [contract, budget] of Object.entries(spec.performance ?? {})) {
        const latency = ["p50_ms", "p95_ms", "p99_ms"].some((k) => budget[k] != null);
        const factory = perf.get(`${f}\0${contract}`);
        trials.push({
          name: `${f}::${contract}[performance]`,
          home: spec,
          keys: [[f, "performance", contract]],
          body: latency && factory && ((ctx) => checkPerformance(contract, budget, factory, this.#perfRuns, ctx)),
          skip: latency
            ? missingBinding("performance", contract)
            : "throughput budgets need a load test; only latency is checked here",
        });
      }
      const roles = Object.keys(spec.security?.authz ?? {});
      if (roles.length) {
        for (const contract of roleContracts(spec)) {
          const fn = authz.get(`${f}\0${contract}`);
          for (const role of roles) {
            trials.push({
              name: `${f}::${contract}[as-${role}]`,
              home: spec,
              keys: [[f, "authorization", contract]],
              body: fn && ((ctx, talk) => checkAuthorization(spec, contract, role, fn, ctx, talk)),
              skip: missingBinding("authorization", contract),
            });
          }
        }
      }
    }

    for (const [ids, name, fn] of this.#tests) {
      const keys = [];
      const requirements = [];
      let home = null;
      for (const ref of ids) {
        try {
          const [spec, id] = index.resolve(ref);
          home = spec;
          const kind = coverageKind(spec, id);
          if (kind) keys.push([spec.feature, kind, id]);
          if (spec.requirements?.[id]) requirements.push(`${spec.feature}:${id}`);
        } catch (error) {
          problems.push(`.test(${JSON.stringify(ref)}, ${JSON.stringify(name)}): ${error.message}`);
        }
      }
      trials.push({ name, home, keys, requirements, body: fn });
    }

    if (problems.length) {
      throw new Error(`invalid spec references:\n  ${problems.join("\n  ")}`);
    }
    return { index, trials };
  }

  /**
   * Run in this process and return the report (for tools and the runtime's own tests).
   * @param {{filter?: string}} [options] run only tests whose name contains `filter`
   */
  async execute(options = {}) {
    const { index, trials } = this.plan();
    const outcomes = new Map();
    const selected = options.filter ? trials.filter((t) => t.name.includes(options.filter)) : trials;
    for (const trial of selected) {
      if (!trial.body) {
        outcomes.set(trial.name, { status: "skipped", message: trial.skip });
        continue;
      }
      try {
        await this.#try(trial);
        outcomes.set(trial.name, { status: "passed" });
      } catch (error) {
        outcomes.set(trial.name, { status: "failed", message: messageOf(error) });
      }
    }
    return this.#report(index, trials, outcomes, Boolean(options.filter));
  }

  /** Register the tests with node:test; prints coverage and enforces strict mode at the end. */
  async run() {
    const { test, after } = await import("node:test");
    let plan;
    try {
      plan = this.plan();
    } catch (error) {
      test("sdd configuration", () => {
        throw error;
      });
      return;
    }
    const { index, trials } = plan;
    const outcomes = new Map();
    for (const trial of trials) {
      if (!trial.body) {
        outcomes.set(trial.name, { status: "skipped", message: trial.skip });
        test(trial.name, { skip: trial.skip }, () => {});
        continue;
      }
      test(trial.name, async () => {
        try {
          await this.#try(trial);
          outcomes.set(trial.name, { status: "passed" });
        } catch (error) {
          outcomes.set(trial.name, { status: "failed", message: messageOf(error) });
          throw error;
        }
      });
    }
    const filtered = [...process.execArgv, ...process.argv].some((arg) =>
      FILTER_FLAGS.some((flag) => arg === flag || arg.startsWith(`${flag}=`)),
    );
    after(() => {
      const report = this.#report(index, trials, outcomes, filtered);
      if (report.strictFailed) process.exitCode = 1;
    });
  }

  #report(index, trials, outcomes, filtered) {
    const passing = (name) => outcomes.get(name)?.status === "passed";
    const uses = [...this.#uses].map((use) => use.split("\0")).filter(([test]) => passing(test));
    /** The contract of a requirement when none of its passing tests used it. */
    const unusedContract = ([feature, kind, name], linked) => {
      if (kind !== "requirement") return null;
      const { contract } = index.specs.find((s) => s.feature === feature).requirements[name];
      const used = uses.some(([t, f, c]) => f === feature && c === contract && linked.some((l) => l.name === t));
      return used ? null : contract;
    };
    /** Why nobody knows that the declared side effects are the real ones. */
    const whyUnproven = ([feature, kind, name], linked) => {
      if (kind !== "requirement") return null;
      const spec = index.specs.find((s) => s.feature === feature);
      if (spec.requirements[name].side_effects == null) return null;
      const shown = linked.filter((t) => passing(t.name)).map((t) => `${t.name}\0${feature}:${name}`);
      if (shown.some((key) => this.#proven.has(key))) return null;
      const told = shown.map((key) => this.#unproven.get(key)).find(Boolean);
      return `its side effects are not proven: ${notSeen() || told || "no passing test of it used a contract"}`;
    };
    const coverage = coverageKeys(index).map((key) => {
      const linked = trials.filter((t) => t.keys.some((k) => sameKey(k, key)));
      const seen = uses.filter(([, f, c, outcome]) => outcome && sameKey([f, "outcome", `${c}.${outcome}`], key));
      const results = [
        ...seen.map(() => ({ status: "passed" })),
        ...linked.map((t) => outcomes.get(t.name)).filter(Boolean),
      ];
      const failed = results.filter((o) => o.status === "failed").length;
      const passed = results.filter((o) => o.status === "passed").length;
      let status;
      let detail;
      if (failed) [status, detail] = ["failed", `${failed} failing test(s)`];
      else if (passed && unusedContract(key, linked)) {
        status = "unproven";
        detail = `no passing test of it used \`${unusedContract(key, linked)}\` through sdd`;
      } else if (passed && whyUnproven(key, linked)) {
        [status, detail] = ["unproven", whyUnproven(key, linked)];
      } else if (passed) [status, detail] = ["passed", `${results.length} test(s)`];
      else if (results[0]?.status === "skipped") [status, detail] = ["skipped", results[0].message];
      else [status, detail] = ["missing", hint(key)];
      return { feature: key[0], item: label(index, key), status, detail };
    });
    const testsFailed = [...outcomes.values()].some((o) => o.status === "failed");
    const uncovered = coverage.some((line) => line.status !== "passed");
    const report = {
      outcomes: Object.fromEntries(outcomes),
      coverage,
      testsFailed,
      strictFailed: this.#strict && !filtered && !testsFailed && uncovered,
    };
    const lines = ["", "----------------------------- sdd spec coverage -----------------------------"];
    for (const spec of index.specs) {
      const own = coverage.filter((line) => line.feature === spec.feature);
      const covered = own.filter((line) => line.status === "passed").length;
      lines.push(`${spec.feature}: ${covered}/${own.length} spec items covered`);
      for (const line of own.filter((l) => l.status !== "passed")) {
        lines.push(`  ${line.status.padEnd(8)} ${line.item}  (${line.detail})`);
      }
    }
    if (report.strictFailed) lines.push("strict: some spec items are not covered by a passing test");
    else if (this.#strict && filtered) lines.push("strict not enforced: tests were filtered");
    process.stdout.write(`${lines.join("\n")}\n`);
    return report;
  }
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}

// --- checks --------------------------------------------------------------------------

async function checkRuleRow(spec, ruleId, rowNumber, fn, ctx) {
  const rule = spec.rules[ruleId];
  const row = rule.decision_table[rowNumber - 1];
  const inputs = Object.fromEntries(rule.inputs.filter((n) => n in row).map((n) => [n, row[n]]));
  const shown = Object.entries(inputs).map(([k, v]) => `${k}=${JSON.stringify(v)}`);
  const at = `${ruleId} row ${rowNumber} (${shown.join(", ")})`;
  const expected = row.error;
  let outputs;
  try {
    outputs = await fn({ ...inputs }, ctx);
  } catch (error) {
    const code = errorCode(error);
    if (!expected) throw new Failure(`${at}: threw ${describe(error)}`);
    if (errorIdFor(spec, code) === expected && code !== undefined) return;
    throw new Failure(
      `${at}: expected ${expected} (${spec.errors[expected].code}), got error code ${JSON.stringify(code)}`,
    );
  }
  if (expected) {
    throw new Failure(`${at}: expected ${expected}, but it returned ${JSON.stringify(outputs)}`);
  }
  if (outputs === null || typeof outputs !== "object" || Array.isArray(outputs)) {
    throw new Failure(`${at}: the binding must return an object of outputs, got ${JSON.stringify(outputs)}`);
  }
  const mismatches = [];
  for (const name of rule.outputs) {
    if (!(name in row)) continue;
    const want = JSON.stringify(row[name]);
    if (!(name in outputs)) mismatches.push(`${name}: expected ${want}, got nothing`);
    else if (JSON.stringify(outputs[name]) !== want) {
      mismatches.push(`${name}: expected ${want}, got ${JSON.stringify(outputs[name])}`);
    }
  }
  if (mismatches.length) throw new Failure(`${at}:\n  ${mismatches.join("\n  ")}`);
}

async function checkState(machine, name, spec, source, ctx) {
  const first = await machine.start(source, ctx);
  const state = await machine.stateOf(first, ctx);
  if (state !== source) {
    throw new Failure(`start(${JSON.stringify(source)}) returned an entity in state ${JSON.stringify(state)}`);
  }
  const allowed = spec.transitions[source];
  const problems = [];
  for (const target of Object.keys(spec.transitions)) {
    const entity = await machine.start(source, ctx);
    const isAllowed = allowed.includes(target);
    let refusal = null;
    try {
      await machine.apply(entity, target, ctx);
    } catch (error) {
      refusal = error;
    }
    const now = await machine.stateOf(entity, ctx);
    if (refusal && isAllowed) {
      problems.push(`${source} -> ${target} is allowed but failed: ${describe(refusal)}`);
    } else if (refusal && now !== source) {
      problems.push(`${source} -> ${target} was refused but the state became ${JSON.stringify(now)}`);
    } else if (!refusal && !isAllowed) {
      problems.push(`${source} -> ${target} is forbidden but was accepted`);
    } else if (!refusal && now !== target) {
      problems.push(`${source} -> ${target} succeeded but the state is ${JSON.stringify(now)}`);
    }
  }
  if (problems.length) {
    throw new Failure(`state machine \`${name}\` from \`${source}\`:\n  - ${problems.join("\n  - ")}`);
  }
}

async function checkPerformance(name, budget, factory, runs, ctx) {
  const work = await factory(ctx);
  for (let i = 0; i < Math.min(runs, 3); i++) await work();
  const samples = [];
  for (let i = 0; i < runs; i++) {
    const start = clock.now();
    await work();
    samples.push(clock.now() - start);
  }
  samples.sort((a, b) => a - b);
  const percentile = (p) => samples[Math.max(0, Math.ceil((p / 100) * samples.length) - 1)];
  const problems = [];
  for (const [label, p, key] of [["p50", 50, "p50_ms"], ["p95", 95, "p95_ms"], ["p99", 99, "p99_ms"]]) {
    const limit = budget[key];
    if (limit == null) continue;
    const got = percentile(p);
    if (got > limit) problems.push(`${label} ${got.toFixed(2)} ms exceeds the budget of ${limit} ms`);
  }
  if (problems.length) throw new Failure(`\`${name}\` over ${runs} runs:\n  - ${problems.join("\n  - ")}`);
}

async function checkAuthorization(spec, contract, role, fn, ctx, talk) {
  const allowed = spec.security.authz[role].includes(contract);
  const deniedId = spec.security.denied_error ?? null;
  const denial = deniedId ? `${deniedId} (${spec.errors[deniedId].code})` : "an error";
  let refusal = null;
  try {
    const result = await fn(role, ctx);
    if (result instanceof Answer && result.exception) throw result.exception;
  } catch (error) {
    if (error instanceof Failure) throw error;
    refusal = error;
  }
  if (refusal === null) {
    if (!allowed) {
      throw new Failure(`role \`${role}\` may not call \`${contract}\`, but the call succeeded (expected ${denial})`);
    }
    return;
  }
  const code = errorCode(refusal);
  const isDenial = deniedId === null || (code !== undefined && errorIdFor(spec, code) === deniedId);
  if (!isDenial) {
    throw new Failure(
      `calling \`${contract}\` as \`${role}\` threw ${describe(refusal)}, which is not a denial (expected ${denial} or success)`,
    );
  }
  if (allowed) throw new Failure(`role \`${role}\` may call \`${contract}\`, but was denied`);
  talk.denied = true;
  if (!notSeen() && !talk.used) {
    throw new Failure(
      `nobody saw what the refused call of \`${contract}\` did: the binding must use the contract through its ctx`,
    );
  }
}
