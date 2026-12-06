import { readFileSync } from "node:fs";

const job = JSON.parse(readFileSync(0, "utf8"));
const engine = job.language === "lua" ? await import("./lua.mjs") : await import("./quickjs.mjs");
await engine.run(job);
