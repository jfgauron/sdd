/**
 * Runtime for sdd specs, for JavaScript and TypeScript (node:test).
 *
 * Specs are written in YAML and validated by the `sdd` CLI; the runner reads them
 * (through `sdd export`) and turns them into tests:
 *
 *     await new Runner({ specs: ["spec"], strict: true })
 *       .rule("BR-001", ({ total_cents }) => ({ status: approve(total_cents) }))
 *       .test("FR-001", "places an order", async (ctx) => { ... })
 *       .run();
 *
 * Errors are matched to the spec's error catalog by code: throw errors with a `code`
 * property holding the spec error's `code` (e.g. "CART_EMPTY").
 */

/** JSON as declared in specs. */
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

/** A spec violation found by a guard, the effects recorder or a generated test. */
export class Failure extends Error {}

/** A recorded change to a table: a row delta (`1`, `-2`) or a word (`"updated"`). */
export type DbChange = number | string;

export interface Recorded {
  db: [string, DbChange][];
  events: string[];
  calls: [string, string][];
  cacheWrites: string[];
  cacheInvalidations: string[];
}

/** How many times an event or call must happen; `null` means at least once (the spec's `any`). */
export type Count = number | null;

/** A requirement's declared `side_effects`, as `sdd export` gives them. */
export interface SideEffects {
  db?: Record<string, number | string>;
  events?: { name: string; count: Count }[];
  external_calls?: { service: string; operation: string; count: Count; when?: string | null }[];
  cache_set?: string[];
  cache_invalidated?: string[];
}

/**
 * Records a test's side effects; hand it to your test doubles. A requirement test that
 * calls neither `verify()` nor `assertNone()` is verified automatically when it ends.
 */
export class Effects {
  db(table: string, change: DbChange): void;
  event(name: string): void;
  call(service: string, operation: string): void;
  cacheSet(key: string): void;
  cacheInvalidated(key: string): void;
  /** Forget everything recorded so far (call it after a test's setup). */
  clear(): void;
  recorded(): Recorded;
  isEmpty(): boolean;
  /** Whether `verify()` or `assertNone()` was called (`clear()` does not reset it). */
  readonly verified: boolean;
  /** Fail if anything at all was recorded (e.g. at the end of a failure path). */
  assertNone(): void;
  /** Check the recording against the requirement the test is registered for (or `requirement`). */
  verify(requirement?: string): void;
}

/** Problems found comparing a recording with declared side effects (empty if they match). */
export function compare(expected: SideEffects, recorded: Recorded): string[];

/** Validate `instance` against a JSON Schema (formats included); throws a Failure. */
export function validate(schema: object, instance: unknown, what: string): void;

type Awaitable<T> = T | Promise<T>;

/** Calls an implementation and enforces its contract. Get one with `ctx.contract(name)`. */
export class ContractGuard {
  readonly name: string;
  /** Validate `input`, call `fn(input)`, validate its result; a thrown error fails the test. */
  call<I, T>(input: I, fn: (input: I) => Promise<T>): Promise<T>;
  call<I, T>(input: I, fn: (input: I) => T): T;
  /** Validate `input`, call `fn(input)`, and require it to throw `errorId` (e.g. "ERR-001"). */
  expectError<I>(errorId: string, input: I, fn: (input: I) => Promise<unknown>): Promise<void>;
  expectError<I>(errorId: string, input: I, fn: (input: I) => unknown): void;
}

/** What a registered test gets. */
export interface TestContext {
  /** The test's side-effect recorder. */
  readonly effects: Effects;
  /** A guard enforcing contract `name` ("place_order" or "feature:place_order"). */
  contract(name: string): ContractGuard;
}

/** Binds a spec state machine: allowed transitions must succeed, others must throw. */
export interface StateMachine<E> {
  /** An entity in `state`. */
  start(state: string): Awaitable<E>;
  /** Attempt the transition; throw if it is refused. */
  apply(entity: E, target: string): Awaitable<void>;
  /** The entity's current state. */
  stateOf(entity: E): Awaitable<string>;
}

export interface RunnerOptions {
  /** Spec files or directories, relative to `root` (default ["spec"]). */
  specs?: string[];
  /** Fail the run when a spec item has no passing test (not enforced on filtered runs). */
  strict?: boolean;
  /** Timed runs per performance budget (default 30). */
  perfRuns?: number;
  /** Project root, where `sdd export` runs (default: the current directory). */
  root?: string;
  /** An already exported spec document, instead of running `sdd export`. */
  ir?: object;
}

export type Outcome =
  | { status: "passed" }
  | { status: "failed"; message: string }
  | { status: "skipped"; message: string };

export interface CoverageLine {
  feature: string;
  item: string;
  status: "passed" | "failed" | "skipped" | "missing";
  detail: string;
}

export interface Report {
  outcomes: Record<string, Outcome>;
  coverage: CoverageLine[];
  testsFailed: boolean;
  strictFailed: boolean;
}

export const IR_VERSION: number;

/** Builds and runs the spec tests. */
export class Runner {
  constructor(options?: RunnerOptions);
  /** Bind a business rule: `fn(inputs)` returns the row's outputs, or throws the row's error. */
  rule(id: string, fn: (inputs: Record<string, any>) => Awaitable<Record<string, Json>>): this;
  /** Bind a state machine; every (from, to) pair is tried. */
  stateMachine<E>(name: string, machine: StateMachine<E>): this;
  /** Bind a performance budget: `factory()` does the setup and returns the code to time. */
  performance(contract: string, factory: () => Awaitable<() => unknown>): this;
  /** Bind the authorization matrix for a contract; a refused call must leave `effects` empty. */
  authorization(contract: string, fn: (role: string, effects: Effects) => unknown): this;
  /** Register a test verifying one or more spec items ("FR-001" or ["FR-001", "FR-002"]). */
  test(ids: string | string[], name: string, fn: (ctx: TestContext) => unknown): this;
  /** Register the tests with node:test; prints coverage and enforces strict mode at the end. */
  run(): Promise<void>;
  /** Run in this process and return the report; `filter` keeps tests whose name contains it. */
  execute(options?: { filter?: string }): Promise<Report>;
}
