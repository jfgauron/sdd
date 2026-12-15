import { Failure } from "./failure.js";

const EMPTY = Object.freeze({
  db: {},
  events: [],
  external_calls: [],
  cache_set: [],
  cache_invalidated: [],
});

function escapeRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** `"cart:{customer_id}"` matches `"cart:42"`. */
function keyPattern(key) {
  const parts = key.split(/\{[^{}]+\}/).map(escapeRegExp);
  return new RegExp(`^${parts.join(".+?")}$`);
}

function signed(n) {
  return n >= 0 ? `+${n}` : `${n}`;
}

const sorted = (items) => [...new Set(items)].sort();

/** Code-point order, like Python's `sorted`. */
const compareStrings = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

const callName = (service, operation) => `${service}.${operation}`;

function counts(items) {
  const result = new Map();
  for (const item of items) result.set(item, (result.get(item) ?? 0) + 1);
  return result;
}

/**
 * Problems found comparing a recording with declared side effects (empty if they match).
 * `expected` is a requirement's `side_effects`; `recorded` is `effects.recorded()`.
 */
export function compare(expected, recorded) {
  const want = { ...EMPTY, ...expected };
  const problems = [];

  const byTable = new Map();
  for (const [table, change] of recorded.db) {
    if (!byTable.has(table)) byTable.set(table, []);
    byTable.get(table).push(change);
  }
  for (const [table, change] of Object.entries(want.db)) {
    const got = byTable.get(table);
    if (!got) {
      problems.push(`expected a change to \`${table}\` (${change}), none recorded`);
      continue;
    }
    byTable.delete(table);
    if (typeof change === "number") {
      const delta = got.reduce((sum, c) => sum + (typeof c === "number" ? c : 0), 0);
      if (delta !== change) {
        problems.push(`\`${table}\`: expected ${signed(change)} rows, recorded ${signed(delta)}`);
      }
    }
  }
  for (const [table, got] of byTable) {
    problems.push(`undeclared change to \`${table}\`: ${got.join(", ")}`);
  }

  const emitted = counts(recorded.events);
  for (const { name, count } of want.events) {
    const got = emitted.get(name) ?? 0;
    if (got === 0) problems.push(`expected event \`${name}\`, not emitted`);
    else if (count != null && got !== count) problems.push(`event \`${name}\`: expected ${count}, emitted ${got}`);
  }
  const declaredEvents = new Set(want.events.map((e) => e.name));
  for (const name of sorted(recorded.events.filter((e) => !declaredEvents.has(e)))) {
    problems.push(`undeclared event \`${name}\``);
  }

  const made = counts(recorded.calls.map(([service, operation]) => callName(service, operation)));
  const declared = new Map(want.external_calls.map((c) => [callName(c.service, c.operation), c]));
  const byPair = ([s1, o1], [s2, o2]) => compareStrings(s1, s2) || compareStrings(o1, o2);
  const declaredCalls = [...declared.values()].map((c) => [c.service, c.operation, c.count]).sort(byPair);
  for (const [service, operation, count] of declaredCalls) {
    const name = callName(service, operation);
    const got = made.get(name) ?? 0;
    if (got === 0) problems.push(`expected external call \`${name}\`, not made`);
    else if (count != null && got !== count) problems.push(`external call \`${name}\`: expected ${count}, made ${got}`);
  }
  const undeclared = new Set();
  for (const [service, operation] of [...recorded.calls].sort(byPair)) {
    const name = callName(service, operation);
    if (!declared.has(name)) undeclared.add(name);
  }
  for (const name of undeclared) problems.push(`undeclared external call \`${name}\``);

  const caches = [
    ["cache write", want.cache_set, recorded.cacheWrites],
    ["cache invalidation", want.cache_invalidated, recorded.cacheInvalidations],
  ];
  for (const [label, keys, got] of caches) {
    const patterns = keys.map((key) => [keyPattern(key), key]);
    for (const [pattern, key] of patterns) {
      if (!got.some((g) => pattern.test(g))) problems.push(`expected ${label} \`${key}\`, none recorded`);
    }
    for (const key of got) {
      if (!patterns.some(([pattern]) => pattern.test(key))) problems.push(`undeclared ${label} \`${key}\``);
    }
  }
  return problems;
}

/**
 * Records a test's side effects. Hand it to your test doubles:
 * `effects.db("orders", 1)`, `effects.event("OrderPlaced")`, `effects.call("mailer", "send")`.
 * A requirement test that calls neither `verify()` nor `assertNone()` is verified
 * automatically when it ends.
 */
export class Effects {
  #recorded;
  #resolve;
  #requirement;
  #verified = false;

  /** @internal resolve(ref) -> {id, sideEffects}; requirement: the test's default. */
  constructor(resolve = null, requirement = null) {
    this.#resolve = resolve;
    this.#requirement = requirement;
    this.clear();
  }

  /** A row delta (`1`, `-2`) or a word (`"updated"`) for `table`. */
  db(table, change) {
    this.#recorded.db.push([table, change]);
  }

  event(name) {
    this.#recorded.events.push(name);
  }

  call(service, operation) {
    this.#recorded.calls.push([service, operation]);
  }

  cacheSet(key) {
    this.#recorded.cacheWrites.push(key);
  }

  cacheInvalidated(key) {
    this.#recorded.cacheInvalidations.push(key);
  }

  /** Forget everything recorded so far (call it after a test's setup). */
  clear() {
    this.#recorded = { db: [], events: [], calls: [], cacheWrites: [], cacheInvalidations: [] };
  }

  recorded() {
    return structuredClone(this.#recorded);
  }

  isEmpty() {
    return compare(EMPTY, this.#recorded).length === 0;
  }

  /** Whether `verify()` or `assertNone()` was called (`clear()` does not reset it). */
  get verified() {
    return this.#verified;
  }

  /** Fail if anything at all was recorded (e.g. at the end of a failure path). */
  assertNone() {
    this.#verified = true;
    const problems = compare(EMPTY, this.#recorded);
    if (problems.length) {
      throw new Failure(`expected no side effects:\n  - ${problems.join("\n  - ")}`);
    }
  }

  /**
   * Check the recording against the side effects of the requirement the test is
   * registered for (or `requirement`): everything declared happened, nothing else did.
   */
  verify(requirement = this.#requirement) {
    this.#verified = true;
    if (!this.#resolve) {
      throw new Failure("this Effects is not attached to a spec; use ctx.effects in spec tests");
    }
    if (!requirement) {
      throw new Failure(
        'verify() needs a requirement: register the test for exactly one requirement, or call verify("FR-001")',
      );
    }
    const { id, sideEffects } = this.#resolve(requirement);
    if (sideEffects == null) {
      throw new Failure(
        `${id} does not specify side effects. Add side_effects to the spec (use {} if there must be none).`,
      );
    }
    check(id, sideEffects, this.#recorded, "");
  }
}

export const AUTO_VERIFIED = "checked after the test, which did not call verify() or assertNone()";

/**
 * @internal After a passing requirement test that called neither `verify()` nor
 * `assertNone()`: check the recording against each of its requirements that declares
 * side effects, in order. `requirements` is [[id, sideEffects | null], ...].
 */
export function autoVerify(effects, requirements) {
  if (effects.verified) return;
  for (const [id, sideEffects] of requirements) {
    if (sideEffects != null) check(id, sideEffects, effects.recorded(), ` (${AUTO_VERIFIED})`);
  }
}

function check(id, sideEffects, recorded, note) {
  const problems = compare(sideEffects, recorded);
  if (problems.length) {
    throw new Failure(`side effects do not match ${id}${note}:\n  - ${problems.join("\n  - ")}`);
  }
}
