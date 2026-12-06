import { emit } from "./guest-output.mjs";

export async function run({ source, stdin, version, profile }) {
  const { getQuickJS } = version === "0.32.0"
    ? await import("quickjs-emscripten")
    : await import("quickjs-previous");
  const module = await getQuickJS();
  const runtime = module.newRuntime();
  runtime.setMemoryLimit(16 * 1024 * 1024);
  runtime.setMaxStackSize(512 * 1024);
  const deadline = performance.now() + 1500;
  const expired = () => performance.now() >= deadline;
  runtime.setInterruptHandler(expired);
  const vm = runtime.newContext();
  for (const [name, fd] of [["__stdout", 1], ["__stderr", 2]]) {
    const fn = vm.newFunction(name, (encoded) => {
      emit(fd, JSON.parse(vm.getString(encoded)));
    });
    vm.setProp(vm.global, name, fn);
    fn.dispose();
  }

  const setup = vm.evalCode(`
    ((out, err, input) => {
      delete globalThis.__stdout;
      delete globalThis.__stderr;
      const stringify = JSON.stringify;
      const string = String;
      const lines = input === "" ? [] : input.split(/\\r?\\n/);
      if (input.endsWith("\\n")) lines.pop();
      let index = 0;
      globalThis.readline = () => index < lines.length ? lines[index++] : null;
      const printer = write => (...args) => {
        let line = "";
        for (let i = 0; i < args.length; i++) line += (i ? " " : "") + string(args[i]);
        write(stringify(line + "\\n"));
      };
      globalThis.print = printer(out);
      globalThis.console = { log: print, error: printer(err) };
    })(__stdout, __stderr, ${JSON.stringify(stdin)});
  `, "stdio.js", { type: "global" });
  vm.unwrapResult(setup).dispose();
  const describe = vm.unwrapResult(vm.evalCode("String", "error.js", { type: "global" }));

  const strict = profile === "quickjs-strict-stdio";
  for (const compileOnly of [true, false]) {
    const result = vm.evalCode(source, "homework.js", { type: "global", strict, compileOnly });
    if (result.error) {
      if (expired()) process.exit(12);
      // Conversion of a guest-thrown object also runs under the wall deadline.
      let message = "Execution error";
      const description = vm.callFunction(describe, vm.undefined, result.error);
      if (description.value && vm.typeof(description.value) === "string") {
        message = vm.getString(description.value);
      }
      if (expired()) process.exit(12);
      emit(2, message + "\n");
      process.exit(compileOnly ? 10 : 11);
    }
    result.value.dispose();
  }
}
