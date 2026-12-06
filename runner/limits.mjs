const installedRuntimes = [
  ...["0.32.0", "0.31.0"].flatMap(version =>
    ["quickjs-stdio", "quickjs-strict-stdio"].map(profile => ({ language: "javascript", version, profile }))
  ),
  { language: "lua", version: "5.4.5", profile: "lua-stdio" },
];

export function enabledRuntimes(setting) {
  if (setting === undefined) return installedRuntimes;
  if (setting.trim() === "") return [];
  const selected = new Set(setting.split(",").map(value => value.trim()));
  const enabled = installedRuntimes.filter(({ language, version, profile }) =>
    selected.delete(`${language}/${version}/${profile}`)
  );
  if (selected.size) throw new Error(`Unknown RUNNER_PROFILES entries: ${[...selected].join(", ")}`);
  return enabled;
}

export const sourceBytes = 64 * 1024;
export const stdinBytes = 32 * 1024;
export const outputBytes = 16 * 1024;
export const wallMs = 3000;
export const concurrency = 2;
