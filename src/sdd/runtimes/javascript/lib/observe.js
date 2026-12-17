// The tests start again in a process that sdd sees from its start: `node --test` alone does what
// `sdd test` does. index.js imports this first.
import { spawnSync } from "node:child_process";
import { constants } from "node:os";

import { sddBin } from "./session.js";

if (!process.env.SDD_SESSION && !process.env.SDD_UNSEEN) {
  const words = [process.execPath, ...process.execArgv, ...process.argv.slice(1)];
  const { error, status, signal } = spawnSync(sddBin(), ["test", "--", ...words], { stdio: "inherit" });
  // Without sdd, the runner tells what is wrong.
  if (!error) process.exit(signal ? 128 + constants.signals[signal] : status);
}
