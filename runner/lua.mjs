import { readFileSync } from "node:fs";
import { LuaFactory, LuaLibraries } from "wasmoon";
import { emit } from "./guest-output.mjs";

export async function run({ source, stdin }) {
  const factory = new LuaFactory();
  const engine = await factory.createEngine({
    openStandardLibs: false, injectObjects: false, enableProxy: false, traceAllocations: true,
  });
  const state = engine.global;
  state.setMemoryMax(16 * 1024 * 1024);
  for (const library of [LuaLibraries.Base, LuaLibraries.Math, LuaLibraries.Table, LuaLibraries.String]) {
    state.loadLibrary(library);
  }
  state.set("source", source);
  state.set("input", stdin);
  state.set("stdout", line => emit(1, line));
  state.set("stderr", line => emit(2, line));
  // Only a numeric status from the trusted wrapper crosses the JS boundary.
  process.exitCode = engine.doStringSync(readFileSync(new URL("./lua-stdio.lua", import.meta.url), "utf8"));
}
