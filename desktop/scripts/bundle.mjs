// Bundles the main process into one file, electron-updater included, so the package ships no
// node_modules at all: smaller, and nothing for electron-builder to resolve through pnpm's links.
// The licences of everything bundled go next to it (dist/THIRD_PARTY_LICENSES.txt).
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { build } from "esbuild";

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const result = await build({
  absWorkingDir: root,
  entryPoints: ["src/main.ts"],
  bundle: true,
  platform: "node",
  target: "node22",
  format: "cjs",
  outfile: "dist/main.js",
  external: ["electron"],
  legalComments: "none",
  metafile: true,
  logLevel: "info",
});

// One entry per bundled package, with its LICENSE file.
const packages = new Map();
for (const input of Object.keys(result.metafile.inputs)) {
  const match = /^(.*node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?((?:@[^/]+\/)?[^/]+))\//.exec(input);
  if (!match) continue;
  const [, dir, name] = match;
  if (packages.has(name)) continue;
  const manifest = JSON.parse(readFileSync(path.join(root, dir, "package.json"), "utf8"));
  const licenseFile = readdirSync(path.join(root, dir)).find((file) => /^(licen[cs]e|copying)/i.test(file));
  const text = licenseFile ? readFileSync(path.join(root, dir, licenseFile), "utf8").trim() : `License: ${manifest.license}`;
  packages.set(name, `${name} ${manifest.version} (${manifest.license})\n\n${text}`);
}
const sections = [...packages.keys()].sort().map((name) => packages.get(name));
writeFileSync(
  path.join(root, "dist", "THIRD_PARTY_LICENSES.txt"),
  `Third-party code bundled into dist/main.js\n\n${sections.join(`\n\n${"-".repeat(72)}\n\n`)}\n`,
);
console.log(`bundled: ${[...packages.keys()].sort().join(", ") || "(no packages)"}`);
if (!existsSync(path.join(root, "dist", "main.js"))) process.exit(1);
