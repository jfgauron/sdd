// What a test says to `sdd test`, which sees everything that leaves the program. See
// "The session protocol" in docs/development.md of sdd.
import { execFile } from "node:child_process";
import { closeSync, constants, openSync, readSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { Socket } from "node:net";
import { join, resolve } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { Failure } from "./failure.js";

const CLAIM_MS = 10 * 60 * 1000;
const NEWLINE = 10;

export const sddBin = () => process.env.SDD_BIN || "sdd";

/** Why side effects cannot be proven in this run, or "". */
export function notSeen() {
  if (process.env.SDD_SESSION) return "";
  return process.env.SDD_UNSEEN || "run the tests with `sdd test`: nobody saw what this test did";
}

/** What one test says to the session. */
export class Talk {
  #root;
  #specs;
  #ended = false;
  /** The problems that sdd found, also those that the test ignored. */
  #problems = new Set();
  /** The answers that the test did not check: each has the `name` of its contract. */
  #unchecked = new Set();
  /** The uses that did not end yet. */
  #running = new Set();
  /** The requests without an answer. */
  #waiting = new Set();

  /** `specs` is where the specs are: {paths, root}. `requirements` are those that it shows: feature:FR-001. */
  constructor(test, specs, requirements = []) {
    this.test = test;
    this.#specs = specs.paths;
    this.#root = specs.root;
    this.requirements = requirements;
    this.used = false;
    this.denied = false;
  }

  /** Send one request and wait for the answer. The other code of this process waits too. */
  tell(step, request) {
    return this.#noting(() => {
      const why = notSeen();
      if (why && (step === "begin" || step === "end")) return {};
      if (why) throw new Failure(`a test uses the service \`${request.service}\`: ${why}`);
      return tellSession(this.#request(step, request));
    });
  }

  /** Send one request. The other code of this process runs: it can have the server under test. */
  async ask(step, request) {
    const sent = this.#noting(() =>
      notSeen() ? askExchange({ ...request, step }, this.#specs, this.#root) : askSession(this.#request(step, request)),
    );
    this.#waiting.add(sent);
    try {
      return await sent;
    } catch (error) {
      this.#problems.add(error.message);
      throw error;
    } finally {
      this.#waiting.delete(sent);
    }
  }

  /** A use of the contract `name` starts. Returns what to call when it ended; false: the test ended before. */
  start(name) {
    const use = { name };
    this.#running.add(use);
    return () => this.#running.delete(use) && !this.#ended;
  }

  /** `answer` must be checked. */
  add(answer) {
    this.#unchecked.add(answer);
  }

  checked(answer) {
    this.#unchecked.delete(answer);
  }

  /** The test fails with this problem, also if it ignores it. */
  problem(message) {
    this.#problems.add(message);
  }

  /** The test ended: {problems, proven, unproven}. */
  async finish() {
    const problems = this.#problems;
    const late = new Set([...this.#running].map((use) => use.name));
    for (const name of late) {
      problems.add(`\`${name}\` was used, but the test ended before it did: add \`await\``);
    }
    for (const { name } of this.requirements.length ? this.#unchecked : []) {
      if (!late.has(name)) {
        problems.add(`\`${name}\` was used, but its outcome was never checked: add .expect(...)`);
      }
    }
    this.#ended = true;
    await Promise.allSettled(this.#waiting);
    const found = this.used && !notSeen() ? await askSession(this.#message("finish", { denied: this.denied })) : {};
    return {
      problems: [...new Set([...(found.problems ?? []), ...problems])],
      proven: found.proven ?? [],
      unproven: found.unproven ?? {},
    };
  }

  #noting(send) {
    try {
      if (this.#ended) throw new Failure(`the test "${this.test}" ended before this use of a contract: add \`await\``);
      return send();
    } catch (error) {
      this.#problems.add(error.message);
      throw error;
    }
  }

  #request(step, request) {
    this.used = true;
    const environ = step === "exchange" || step === "prepare" ? { ...process.env } : undefined;
    return this.#message(step, { ...request, environ });
  }

  #message(step, request) {
    const specs = this.#specs.map((path) => resolve(this.#root, path));
    return { ...request, do: step, test: this.test, specs, requirements: this.requirements };
  }
}

function tellSession(request) {
  const line = encode(request);
  const deadline = Date.now() + CLAIM_MS;
  let place;
  while (!(place = claim(deadline))) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10);
  try {
    send(place, line);
    return read(readLine(join(place, "answer")));
  } finally {
    rmSync(join(place, "claimed"));
  }
}

async function askSession(request) {
  const line = encode(request);
  const deadline = Date.now() + CLAIM_MS;
  let place;
  while (!(place = claim(deadline))) await sleep(10);
  try {
    send(place, line);
    return read(await waitForLine(join(place, "answer")));
  } finally {
    rmSync(join(place, "claimed"));
  }
}

const encode = (request) => `${JSON.stringify(request)}\n`;

/** Take a free place of the session; undefined if there is none now. */
function claim(deadline) {
  if (Date.now() > deadline) throw new Failure("`sdd test` does not answer");
  const session = process.env.SDD_SESSION;
  for (const name of readdirSync(session).filter((n) => /^\d+$/.test(n))) {
    const place = join(session, name);
    try {
      closeSync(openSync(join(place, "claimed"), "wx", 0o600));
      return place;
    } catch (error) {
      if (error.code !== "EEXIST") throw new Failure(`cannot talk to \`sdd test\`: ${error.message}`);
    }
  }
  return undefined;
}

/** sdd always reads, so this does not block for long. */
function send(place, line) {
  const ask = openSync(join(place, "ask"), constants.O_WRONLY);
  try {
    writeFileSync(ask, line);
  } finally {
    closeSync(ask);
  }
}

// sdd keeps the pipe open: its end never comes, only the end of the line.
function readLine(path) {
  const answer = openSync(path, constants.O_RDONLY);
  try {
    const chunks = [];
    do {
      const chunk = Buffer.alloc(65536);
      const size = readSync(answer, chunk);
      if (size === 0) throw new Failure("`sdd test` gave no answer");
      chunks.push(chunk.subarray(0, size));
    } while (chunks.at(-1).at(-1) !== NEWLINE);
    return Buffer.concat(chunks).toString();
  } finally {
    closeSync(answer);
  }
}

function waitForLine(path) {
  return new Promise((done, fail) => {
    const answer = new Socket({ fd: openSync(path, constants.O_RDONLY), readable: true, writable: false });
    const chunks = [];
    answer.on("data", (chunk) => {
      chunks.push(chunk);
      if (chunk.at(-1) !== NEWLINE) return;
      answer.destroy();
      done(Buffer.concat(chunks).toString());
    });
    answer.on("error", (error) => fail(new Failure(`cannot talk to \`sdd test\`: ${error.message}`)));
    answer.on("close", () => fail(new Failure("`sdd test` gave no answer")));
  });
}

/** Send one request to `sdd exchange`, which knows the specs in `paths` (relative to `root`). */
async function askExchange(request, paths, root) {
  const output = await new Promise((done, fail) => {
    const options = { cwd: root, maxBuffer: 256 * 1024 * 1024 };
    const child = execFile(sddBin(), ["exchange", ...paths], options, (error, stdout, stderr) => {
      if (!error) return done(stdout);
      const reason = typeof error.code === "number" ? `exit status ${error.code}` : error.message;
      fail(new Failure(`\`sdd exchange\` failed: ${reason}\n${stderr.trim()}`));
    });
    child.stdin.on("error", () => {}); // it ended before it read the request: the status tells why
    child.stdin.end(JSON.stringify(request));
  });
  return read(output);
}

function read(output) {
  let answer;
  try {
    answer = JSON.parse(output);
  } catch (error) {
    throw new Failure(`cannot read the answer of sdd: ${error.message}`);
  }
  if (!answer.ok) throw new Failure(answer.problem);
  return answer;
}

/** The options of a guard, as sdd reads them. */
export const sddOptions = ({ baseUrl, directory, environment, timeout }) => ({
  base_url: baseUrl,
  directory: directory === undefined ? undefined : resolve(directory),
  environment,
  timeout,
});

/** A service of tests/wiring.yaml. Get one with `ctx.service(name)`. */
export class Service {
  #talk;

  constructor(name, talk) {
    this.name = name;
    this.#talk = talk;
  }

  address() {
    return this.#talk.tell("service", { service: this.name }).address;
  }

  answer(operation, ...answers) {
    this.#talk.tell("service", { service: this.name, operation, answers });
  }

  received() {
    return this.#talk.tell("service", { service: this.name, received: true }).received;
  }
}
