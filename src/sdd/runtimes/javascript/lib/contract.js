import Ajv2020Module from "ajv/dist/2020.js";
import addFormatsModule from "ajv-formats";

import { Failure, describe, errorCode } from "./failure.js";

const Ajv2020 = Ajv2020Module.default ?? Ajv2020Module;
const addFormats = addFormatsModule.default ?? addFormatsModule;

const ajv = new Ajv2020({ allErrors: true, strict: false });
addFormats(ajv);
const compiled = new WeakMap();

const isPromise = (value) => value != null && typeof value.then === "function";

/** Validate `instance` against a JSON Schema (formats included); throws a Failure. */
export function validate(schema, instance, what) {
  let check = compiled.get(schema);
  if (!check) {
    try {
      check = ajv.compile(schema);
    } catch (error) {
      throw new Failure(`${what}: invalid schema: ${error.message}`);
    }
    compiled.set(schema, check);
  }
  if (check(instance)) return;
  const problems = check.errors
    .map((e) => {
      const path = e.instancePath.replace(/^\//, "") || "<root>";
      const detail = e.params?.additionalProperty
        ? `${e.message} (${e.params.additionalProperty})`
        : e.message;
      return `${path}: ${detail}`;
    })
    .sort();
  throw new Failure(`${what} violates its schema:\n  - ${problems.join("\n  - ")}`);
}

/** JSON as the schema sees it (class instances become plain objects). */
function toJson(value) {
  return value === undefined ? null : JSON.parse(JSON.stringify(value));
}

/** Calls an implementation and enforces its contract. Get one with `ctx.contract(name)`. */
export class ContractGuard {
  #spec;

  constructor(spec, name) {
    const contract = spec.contracts?.[name];
    if (!contract) throw new Failure(`unknown contract \`${name}\` in ${spec.feature}`);
    this.#spec = spec;
    this.name = name;
    this.contract = contract;
  }

  /**
   * Validate `input`, call `fn(input)`, validate its result. A thrown error fails the
   * test (use `expectError` when an error is expected). Returns what `fn` returns (a
   * promise if `fn` is async).
   */
  call(input, fn) {
    this.#checkInput(input);
    const succeeded = (value) => {
      if (this.contract.output) {
        validate(this.contract.output, toJson(value), `${this.name} output`);
      }
      return value;
    };
    const failed = (error) => {
      if (error instanceof Failure) throw error;
      const id = this.#declared(error);
      throw new Failure(`\`${this.name}\` failed with ${id} (${errorCode(error)}): ${describe(error)}`);
    };
    let result;
    try {
      result = fn(input);
    } catch (error) {
      failed(error);
    }
    return isPromise(result) ? result.then(succeeded, failed) : succeeded(result);
  }

  /** Validate `input`, call `fn(input)`, and require it to fail with `errorId`. */
  expectError(errorId, input, fn) {
    const expected = this.#spec.errors?.[errorId];
    if (!expected) throw new Failure(`unknown error ${errorId}`);
    this.#checkInput(input);
    const succeeded = () => {
      throw new Failure(`expected ${errorId} (${expected.code}), but \`${this.name}\` succeeded`);
    };
    const failed = (error) => {
      if (error instanceof Failure) throw error;
      const id = this.#declared(error);
      if (id !== errorId) {
        throw new Failure(
          `expected ${errorId} (${expected.code}), got ${id} (${errorCode(error)}): ${describe(error)}`,
        );
      }
    };
    let result;
    try {
      result = fn(input);
    } catch (error) {
      return failed(error);
    }
    return isPromise(result) ? result.then(succeeded, failed) : succeeded();
  }

  #checkInput(input) {
    validate(this.contract.input, toJson(input), `${this.name} input`);
  }

  #declared(error) {
    const code = errorCode(error);
    const id = errorIdFor(this.#spec, code);
    if (!id) {
      throw new Failure(
        `\`${this.name}\` threw ${describe(error)} (code ${JSON.stringify(code)}), which is not in the spec's error catalog`,
      );
    }
    if (!(this.contract.raises ?? []).includes(id)) {
      throw new Failure(
        `\`${this.name}\` threw ${id} (${code}), which the contract does not declare in raises`,
      );
    }
    return id;
  }
}

/** The catalog ID for an error code (`"CART_EMPTY"`) or an ID (`"ERR-001"`). */
export function errorIdFor(spec, code) {
  if (code === undefined) return undefined;
  for (const [id, error] of Object.entries(spec.errors ?? {})) {
    if (error.code === code || id === code) return id;
  }
  return undefined;
}
