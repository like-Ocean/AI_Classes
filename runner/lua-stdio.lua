-- This chunk owns the real globals. Text-only homework receives a fresh _ENV.
local find, sub = string.find, string.sub
local concat = table.concat
local position = 1
local function readline(mode)
    if mode and mode ~= "*l" and mode ~= "l" then error("expected line input") end
    if position > #input then return nil end
    local newline = find(input, "\n", position, true)
    local line = sub(input, position, newline and newline - 1 or #input)
    position = newline and newline + 1 or #input + 1
    if newline and sub(line, -1) == "\r" then return sub(line, 1, -2) end
    return line
end

local function printline(...)
    local args = {}
    for i = 1, select("#", ...) do args[i] = tostring(select(i, ...)) end
    stdout(concat(args, "\t") .. "\n")
end

local env = {
    _VERSION = _VERSION, assert = assert, error = error, ipairs = ipairs,
    pairs = pairs, next = next, select = select, tonumber = tonumber,
    tostring = tostring, type = type, pcall = pcall,
    math = math, table = table, string = string,
    readline = readline, io = {read = readline}, print = printline,
}
env._G = env
local chunk, reason = load(source, "homework.lua", "t", env)
if not chunk then
    stderr(reason .. "\n")
    return 10
end
local ok, message = pcall(chunk)
if not ok then
    stderr(tostring(message) .. "\n")
    return 11
end
return 0
