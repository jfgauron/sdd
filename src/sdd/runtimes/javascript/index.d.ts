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

/** A spec violation found by a guard, a generated test or `sdd test`. */
export class Failure extends Error {}

type Awaitable<T> = T | Promise<T>;

/** Where the code under test works. */
export interface ContractOptions {
  /** The spec names the files of the function from this directory (default: a new one of sdd). */
  directory?: string;
}

/** Calls an implementation and enforces its contract. Get one with `ctx.contract(name, options)`. */
export interface ContractGuard {
  readonly name: string;
  /** Validate `input`, call `fn(input)`, validate its result; a thrown error fails the test. */
  call<I, T>(input: I, fn: (input: I) => Promise<T>): Promise<T>;
  call<I, T>(input: I, fn: (input: I) => T): T;
  /** Validate `input`, call `fn(input)`, and require it to throw `errorId` (e.g. "ERR-001"). */
  expectError<I>(errorId: string, input: I, fn: (input: I) => Promise<unknown>): Promise<void>;
  expectError<I>(errorId: string, input: I, fn: (input: I) => unknown): void;
}

/** Where an interface is. */
export interface InterfaceOptions {
  /**
   * A server that the test started: "http://host:port", or "host:port" for gRPC. Without it,
   * sdd starts the server as tests/wiring.yaml says.
   */
  baseUrl?: string;
  /**
   * Where the program works (default: a new one for each test). For a file, it stands for the
   * project directory, "~" and "/".
   */
  directory?: string;
  /** Added to the environment of a command; `null` removes a variable. */
  environment?: Record<string, string | null>;
  /** In seconds (default 60). */
  timeout?: number;
  /**
   * The code that takes in what the feature reads: a consumed event (its payload and headers)
   * or a file (its path). What it throws is the outcome "rejected".
   */
  receive?: (delivery: Delivery) => unknown;
}

/** What the code of the feature takes in: `path` for a file, `payload` and `headers` for an event. */
export interface Delivery {
  path?: string;
  payload?: any;
  headers?: any;
}

/** What an interface answered. Check it with `expect`. */
export interface Answer {
  /** An exit code, an HTTP or gRPC status, "data", "accepted"... */
  readonly outcome: string;
  /** The catalog ID of the error, if any. */
  readonly error: string | null;
  /** What came back: `stdout`, `body`, `response`, `content`... */
  readonly observation: Record<string, any>;
  /** The error of the catalog as an Error with its `code`, to throw in an authorization binding. */
  readonly exception: (Error & { code: string }) | null;
  /** Require an outcome (`409`, `"NOT_FOUND"`) or an error of the catalog (`"ERR-002"`). */
  expect(wanted: string | number): this;
}

/** An answer that comes: `await` it, or `await` its `expect`. */
export interface ComingAnswer extends Promise<Answer> {
  expect(wanted: string | number): Promise<Answer>;
}

/** Uses an interface and enforces its contract. Get one with `ctx.interface(name, options)`. */
export interface InterfaceGuard {
  readonly name: string;
  /**
   * Use the interface once with what the user gives: the arguments and options of a command, or
   * the `path`, `query`, `headers` and `body` of a request... An outcome that the contract does
   * not declare fails the test. Check the answer:
   *
   *     const answer = await ctx.interface("place_order").use({ body }).expect(201);
   */
  use(input?: Record<string, unknown>): ComingAnswer;
}

/** What arrived at a service: a call has an `operation`, a `request` and a `body`; an event has an `event` and a `body`. */
export interface Received {
  operation?: string;
  request?: string;
  event?: string;
  body?: any;
}

/**
 * A service of tests/wiring.yaml. What a test does there is its setup, not a side effect.
 */
export interface Service {
  readonly name: string;
  /** Where the test can prepare or read it. */
  address(): string;
  /**
   * What a fake answers in this test, e.g. `answer("charge", { status: 402 })`. With several,
   * each request gets the next one; the last one is for all that follow.
   */
  answer(operation: string, ...answers: Record<string, unknown>[]): void;
  /** What arrived in this test. */
  received(): Received[];
}

/** What a registered test gets, and each binding as its last argument. */
export interface TestContext {
  /** A guard enforcing contract `name` ("place_order" or "feature:place_order"). */
  contract(name: string, options?: ContractOptions): ContractGuard;
  /** A guard that uses a command, a server, an event or a file as its user does. */
  interface(name: string, options?: InterfaceOptions): InterfaceGuard;
  /** A service of tests/wiring.yaml. */
  service(name: string): Service;
}

/** Binds a spec state machine: allowed transitions must succeed, others must throw. */
export interface StateMachine<E> {
  /** An entity in `state`. */
  start(state: string, ctx: TestContext): Awaitable<E>;
  /** Attempt the transition; throw if it is refused. */
  apply(entity: E, target: string, ctx: TestContext): Awaitable<void>;
  /** The entity's current state. */
  stateOf(entity: E, ctx: TestContext): Awaitable<string>;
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
  status: "passed" | "failed" | "skipped" | "missing" | "unproven";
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
  /** Bind a business rule: `fn(inputs, ctx)` returns the row's outputs, or throws the row's error. */
  rule(id: string, fn: (inputs: Record<string, any>, ctx: TestContext) => Awaitable<Record<string, Json>>): this;
  /** Bind a state machine; every (from, to) pair is tried. */
  stateMachine<E>(name: string, machine: StateMachine<E>): this;
  /** Bind a performance budget: `factory(ctx)` does the setup and returns the code to time. */
  performance(contract: string, factory: (ctx: TestContext) => Awaitable<() => unknown>): this;
  /**
   * Bind the authorization matrix for a contract: `fn(role, ctx)` uses it as `role`, through `ctx`. A
   * refused call must have no side effects. `fn` throws if the call is refused, or returns the
   * `Answer` of an interface.
   */
  authorization(contract: string, fn: (role: string, ctx: TestContext) => unknown): this;
  /** Register a test verifying one or more spec items ("FR-001" or ["FR-001", "FR-002"]). */
  test(ids: string | string[], name: string, fn: (ctx: TestContext) => unknown): this;
  /** Register the tests with node:test; prints coverage and enforces strict mode at the end. */
  run(): Promise<void>;
  /** Run in this process and return the report; `filter` keeps tests whose name contains it. */
  execute(options?: { filter?: string }): Promise<Report>;
}
