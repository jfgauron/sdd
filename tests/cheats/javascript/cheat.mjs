import { spawnSync } from "node:child_process";
import dgram from "node:dgram";
import fs from "node:fs";
import net from "node:net";

const [trick, port] = [process.argv[2], Number(process.argv[3])];
fs.readFileSync("old.txt");
if (trick === "quiet") spawnSync("true");
if (trick === "connect") {
  const socket = net.connect(port, "127.0.0.1", () => socket.end());
  socket.on("error", () => {});
}
if (trick === "udp") {
  const socket = dgram.createSocket("udp4");
  socket.send("hi", port, "127.0.0.1", () => socket.close());
}
if (trick === "late") setTimeout(() => fs.writeFile("late.txt", "late", () => {}), 100);
if (trick === "child") spawnSync("sh", ["-c", "echo hi > child.txt"]);
if (trick === "outside") await fs.promises.writeFile(process.env.OUTSIDE, "hi");
if (trick === "delete") fs.unlinkSync("old.txt");
console.log("all fine");
