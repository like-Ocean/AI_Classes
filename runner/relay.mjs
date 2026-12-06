import net from "node:net";

const unavailable = 'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n' +
  'Content-Type: application/json\r\n\r\n{"detail":"Execution service unavailable"}';

// Forward bytes only to the fixed Unix socket. Clients cannot select a destination.
const relay = net.createServer({ allowHalfOpen: true }, client => {
  const runner = net.createConnection({ path: "/run/homework/runner.sock", allowHalfOpen: true });
  let responseStarted = false;
  runner.once("data", () => { responseStarted = true; });
  runner.on("error", () => {
    if (responseStarted || client.destroyed) client.destroy();
    else client.end(unavailable);
  });
  client.on("error", () => client.destroy());
  client.on("close", () => runner.destroy());
  client.setTimeout(15000, () => client.destroy());
  client.pipe(runner);
  runner.pipe(client);
});
relay.maxConnections = 64;
relay.listen(18102, "0.0.0.0");
