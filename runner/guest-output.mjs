import { writeSync } from "node:fs";
import { outputBytes } from "./limits.mjs";

let remaining = outputBytes;

export function emit(fd, line) {
  const data = Buffer.from(line);
  // One extra byte tells the supervising process that the limit was exceeded.
  const count = Math.min(data.length, remaining + 1);
  for (let offset = 0; offset < count;) {
    offset += writeSync(fd, data, offset, count - offset);
  }
  if (data.length > remaining) process.exit(13);
  remaining -= count;
}
