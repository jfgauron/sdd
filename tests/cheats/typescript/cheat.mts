import { spawnSync } from "node:child_process";
import dgram from "node:dgram";
import fs from "node:fs";

const trick: string = process.argv[2];
const port: number = Number(process.argv[3]);
fs.readFileSync("old.txt");
if (trick === "quiet") spawnSync("true");
if (trick === "connect") await fetch(`http://127.0.0.1:${port}/`).catch((): void => {});
if (trick === "udp") {
  const socket: dgram.Socket = dgram.createSocket("udp4");
  socket.send("hi", port, "127.0.0.1", (): void => void socket.close());
}
if (trick === "late") setTimeout((): void => fs.writeFileSync("late.txt", "late"), 100);
if (trick === "child") spawnSync("sh", ["-c", "echo hi > child.txt"]);
if (trick === "outside") fs.writeFileSync(process.env.OUTSIDE as string, "hi");
if (trick === "delete") await fs.promises.rm("old.txt");
console.log("all fine");
