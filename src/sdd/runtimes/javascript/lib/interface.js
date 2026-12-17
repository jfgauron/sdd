// Interface guard: uses a command, a server, a message or a file the way its user does.
// The sdd command does the work, so that every language uses interfaces in the same way.
import { Failure, describe, errorCode } from "./failure.js";
import { sddOptions } from "./session.js";

/** What an interface answered. Check it with `expect`. */
export class Answer {
  #spec;
  #talk;

  constructor({ outcome, error, observation }, name, spec, talk) {
    this.#spec = spec;
    this.#talk = talk;
    this.name = name;
    this.outcome = outcome;
    this.error = error ?? null;
    this.observation = observation;
    const code = spec.errors?.[error]?.code;
    this.exception = code === undefined ? null : Object.assign(new Error(code), { code });
  }

  /** Require an outcome (`409`, `"NOT_FOUND"`) or a catalog error (`"ERR-002"`). */
  expect(wanted) {
    this.#talk.checked(this);
    const got = this.#spec.errors?.[wanted] ? this.error : this.outcome;
    if (got === String(wanted)) return this;
    const error = this.error ? ` (${this.error})` : "";
    throw new Failure(
      `\`${this.name}\`: expected ${wanted}, got outcome ${this.outcome}${error}: ${JSON.stringify(this.observation)}`,
    );
  }
}

/** Uses an interface and enforces its contract. Get one with `ctx.interface(name, options)`. */
export class InterfaceGuard {
  #spec;
  #options;
  #used;
  #talk;

  /** `used(outcome)` records each use. */
  constructor(spec, name, options, used, talk) {
    this.#spec = spec;
    this.#options = options;
    this.#used = used;
    this.#talk = talk;
    this.name = name;
    this.contract = spec.contracts[name];
  }

  /**
   * Use the interface once. An outcome that the contract does not declare, or one that is
   * not as declared, fails the test. Check the answer: `await guard.use(input).expect(201)`.
   */
  use(input = {}) {
    const answered = this.#use(input);
    answered.catch(() => {}); // a test that does not wait for it fails with its problem
    return Object.assign(answered, { expect: (wanted) => answered.then((seen) => seen.expect(wanted)) });
  }

  async #use(input) {
    const ended = this.#talk.start(this.name);
    try {
      const { receive } = this.#options;
      const { mode, kind } = this.contract;
      let told;
      if (mode === "deliver") {
        if (!receive) {
          throw new Failure(`\`${this.name}\`: give the code that reads the ${kind} with \`receive\``);
        }
        told = await this.#deliver(input, receive);
      } else if (receive) {
        throw new Failure(`\`${this.name}\` is a ${kind} interface: sdd uses the real one, not a function`);
      } else {
        told = await this.#ask("exchange", { input });
      }
      this.#used(told.outcome);
      const answer = new Answer(told, this.name, this.#spec, this.#talk);
      this.#talk.add(answer);
      return answer;
    } catch (error) {
      this.#talk.problem(error.message);
      throw error;
    } finally {
      ended();
    }
  }

  async #deliver(input, receive) {
    const { given, refused } = await this.#ask("prepare", { input });
    const judged = { refused };
    try {
      await receive(given);
    } catch (error) {
      judged.message = describe(error);
      judged.error = errorCode(error) ?? judged.message; // without an error, it is "accepted"
      if (error instanceof Failure) {
        await this.#ask("judge", judged).catch(() => {}); // the first problem tells more
        throw error;
      }
    }
    return this.#ask("judge", judged);
  }

  #ask(step, request) {
    const contract = `${this.#spec.feature}:${this.name}`;
    return this.#talk.ask(step, { contract, options: sddOptions(this.#options), ...request });
  }
}
