/** A spec violation found by a guard, the effects recorder or a generated test. */
export class Failure extends Error {
  constructor(message) {
    super(message);
    this.name = "Failure";
  }
}

/** The spec error code carried by a thrown value: `error.code`, or a string thrown as is. */
export function errorCode(error) {
  if (typeof error === "string") return error;
  if (error && typeof error.code === "string") return error.code;
  return undefined;
}

export function describe(error) {
  if (error instanceof Error) return `${error.name}: ${error.message}`;
  return JSON.stringify(error);
}
