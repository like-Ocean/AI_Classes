import { rmSync } from "node:fs";
import http from "node:http";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { concurrency, enabledRuntimes, outputBytes, sourceBytes, stdinBytes, wallMs } from "./limits.mjs";

const runtimes = enabledRuntimes(process.env.RUNNER_PROFILES);
const guestPath = fileURLToPath(new URL("./guest.mjs", import.meta.url));
const statuses = new Map([[0, "ok"], [10, "compile_error"], [11, "runtime_error"],
  [12, "timeout"], [13, "output_limit"]]);
class HttpError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}

async function readJob(req) {
  if (req.headers["content-type"]?.split(";")[0].trim() !== "application/json") {
    throw new HttpError(415, "Expected application/json");
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > 640 * 1024) throw new HttpError(413, "Request too large");
    chunks.push(chunk);
  }
  let job;
  try { job = JSON.parse(Buffer.concat(chunks).toString()); }
  catch { throw new HttpError(400, "Invalid JSON"); }
  const keys = ["language", "version", "profile", "source", "stdin"];
  if (!job || Object.keys(job).length !== keys.length || keys.some(k => typeof job[k] !== "string")) {
    throw new HttpError(422, "Expected language, version, profile, source and stdin strings");
  }
  const runtime = runtimes.find(r => Object.entries(r).every(([key, value]) => job[key] === value));
  if (!runtime) {
    throw new HttpError(422, "Unknown runtime profile");
  }
  if (Buffer.byteLength(job.source) > sourceBytes || Buffer.byteLength(job.stdin) > stdinBytes) {
    throw new HttpError(413, "Source or stdin too large");
  }
  return { ...runtime, source: job.source, stdin: job.stdin };
}

function execute(job) {
  return new Promise((resolve, reject) => {
    // The shell command is constant. Source and stdin travel only over the pipe.
    const child = spawn("/bin/sh", ["-c", 'ulimit -St 2 && exec "$@"', "runner",
      process.execPath, "--max-old-space-size=48", guestPath], {
      env: {}, stdio: ["pipe", "pipe", "pipe"],
    });
    let forcedStatus;
    const stop = status => {
      if (!forcedStatus) forcedStatus = status;
      child.kill("SIGKILL");
    };
    const timer = setTimeout(() => stop("timeout"), wallMs);
    const streams = { stdout: [], stderr: [] };
    let remaining = outputBytes;
    for (const key of Object.keys(streams)) {
      child[key].on("data", chunk => {
        const count = Math.min(remaining, chunk.length);
        if (count) streams[key].push(chunk.subarray(0, count));
        remaining -= count;
        if (chunk.length > count) stop("output_limit");
      });
    }
    child.on("error", reject);
    child.stdin.on("error", () => {}); // The child may already have exited.
    child.on("close", (code, signal) => {
      clearTimeout(timer);
      const status = forcedStatus ?? (signal === "SIGXCPU" ? "timeout" : statuses.get(code));
      if (!status) return reject(new HttpError(503, "Execution service unavailable"));
      resolve({ status, stdout: decode(streams.stdout), stderr: decode(streams.stderr) });
    });
    child.stdin.end(JSON.stringify(job));
  });
}

// Drop an incomplete trailing UTF-8 code point if the byte cap split it.
function decode(chunks) {
  return new TextDecoder("utf-8", { ignoreBOM: true }).decode(Buffer.concat(chunks), { stream: true });
}

let active = 0;
const server = http.createServer({ requestTimeout: 8000, headersTimeout: 5000,
  connectionsCheckingInterval: 1000 }, async (req, res) => {
  function send(code, body) {
    res.writeHead(code, { "content-type": "application/json", "cache-control": "no-store",
      connection: "close" });
    res.end(JSON.stringify(body));
  }
  if (req.method === "GET" && req.url === "/runtimes") return send(200, runtimes);
  if (req.method !== "POST" || req.url !== "/execute") return send(404, { detail: "Unknown route" });
  if (active >= concurrency) return send(429, { detail: "Runner busy" });
  active++;
  try {
    const job = await readJob(req);
    send(200, await execute(job));
  } catch (error) {
    const expected = error instanceof HttpError;
    send(expected ? error.code : 503, { detail: expected ? error.message : "Execution service unavailable" });
  } finally { active--; }
});
server.maxConnections = 64;
// This private volume is shared only with the read-only relay. A crash can
// leave the socket pathname behind when the container restarts.
const socketPath = "/run/homework/runner.sock";
process.umask(0o177);
rmSync(socketPath, { force: true });
server.listen(socketPath);
