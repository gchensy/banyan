// Bundles the MV3 extension into dist/ ready to load unpacked in Chrome / Edge.
// Also collects licenses of any bundled npm packages into dist/THIRD_PARTY_LICENSES.txt.
import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(__dirname);
const dist = path.join(root, "dist");

rmSync(dist, { recursive: true, force: true });
mkdirSync(path.join(dist, "popup"), { recursive: true });

const common = {
  absWorkingDir: root,
  bundle: true,
  platform: "browser",
  target: "chrome120",
  format: "iife",
  legalComments: "none",
  metafile: true,
  logLevel: "info",
};

const results = await Promise.all([
  build({
    ...common,
    entryPoints: ["src/background.ts"],
    outfile: "dist/background.js",
  }),
  build({
    ...common,
    entryPoints: ["src/content.ts"],
    outfile: "dist/content.js",
  }),
  build({
    ...common,
    entryPoints: ["src/popup/popup.ts"],
    outfile: "dist/popup/popup.js",
  }),
]);

// Copy manifest, popup static assets, locales, and icons.
cpSync(path.join(root, "manifest.json"), path.join(dist, "manifest.json"));
cpSync(path.join(root, "src", "popup", "popup.html"), path.join(dist, "popup", "popup.html"));
cpSync(path.join(root, "src", "popup", "popup.css"), path.join(dist, "popup", "popup.css"));
cpSync(path.join(root, "_locales"), path.join(dist, "_locales"), { recursive: true });
cpSync(path.join(root, "icons"), path.join(dist, "icons"), { recursive: true });

// Collect licenses of bundled runtime dependencies.
const packages = new Map();
for (const result of results) {
  for (const input of Object.keys(result.metafile.inputs)) {
    const match = /^(.*node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?((?:@[^/]+\/)?[^/]+))\//.exec(
      input,
    );
    if (!match) continue;
    const [, dir, name] = match;
    if (packages.has(name)) continue;
    const manifest = JSON.parse(readFileSync(path.join(root, dir, "package.json"), "utf8"));
    const licenseFile = readdirSync(path.join(root, dir)).find((file) =>
      /^(licen[cs]e|copying)/i.test(file),
    );
    const text = licenseFile
      ? readFileSync(path.join(root, dir, licenseFile), "utf8").trim()
      : `License: ${manifest.license}`;
    packages.set(name, `${name} ${manifest.version} (${manifest.license})\n\n${text}`);
  }
}

if (packages.size > 0) {
  const sections = [...packages.keys()].sort().map((name) => packages.get(name));
  writeFileSync(
    path.join(dist, "THIRD_PARTY_LICENSES.txt"),
    `Third-party code bundled into Banyan extension\n\n${sections.join(`\n\n${"-".repeat(72)}\n\n`)}\n`,
  );
}

console.log(`bundled packages: ${[...packages.keys()].sort().join(", ") || "(none)"}`);

const requiredOutputs = [
  "manifest.json",
  "background.js",
  "content.js",
  "popup/popup.html",
  "popup/popup.css",
  "popup/popup.js",
  "_locales/zh_CN/messages.json",
  "_locales/en/messages.json",
  "icons/icon-16.png",
  "icons/icon-48.png",
  "icons/icon-128.png",
];
for (const rel of requiredOutputs) {
  if (!existsSync(path.join(dist, rel))) {
    console.error(`Missing build output: dist/${rel}`);
    process.exit(1);
  }
}
