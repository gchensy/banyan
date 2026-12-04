// Installer sizes and the smoke run's memory, as Markdown for the CI job summary, measured against
// docs/13 §1.1 (desktop total ≤ 400 MB): `node scripts/ci-report.mjs <report.json> <title>`.
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const BUDGET_MB = 400;
const [reportFile, title = process.platform] = process.argv.slice(2);
const here = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const release = path.join(here, "release");
const mb = (bytes) => `${(bytes / 1024 / 1024).toFixed(1)} MB`;

const lines = [`### ${title}`, "", "| Installer | Size |", "| --- | --- |"];
for (const file of existsSync(release) ? readdirSync(release).sort() : []) {
  if (/\.(dmg|zip|exe|AppImage|deb)$/.test(file)) lines.push(`| ${file} | ${mb(statSync(path.join(release, file)).size)} |`);
}

let report;
try {
  report = JSON.parse(readFileSync(reportFile, "utf8"));
} catch {
  report = { ok: false, error: `no report at ${reportFile}` };
}
lines.push("");
if (report.error) lines.push(`Smoke run failed: ${report.error}`);
lines.push(`Window signed in: ${report.me?.status === 200 ? `yes, as ${report.me.user}` : `no (${JSON.stringify(report.me)})`}, at \`${report.path}\``);
const left = report.leftAfterClose;
if (left) lines.push(`Left after closing the window: ${left.windows} windows, ${left.webContents.length} web contents`);
for (const [label, key] of [
  ["Window open", "windowOpen"],
  ["Tray only", "trayOnly"],
]) {
  const m = report[key];
  if (!m) continue;
  const parts = m.processes.map((p) => `${p.type} ${p.ownMb}`).join(", ");
  const verdict = m.totalOwnMb <= BUDGET_MB ? "within" : "OVER";
  lines.push(
    `- **${label}: ${m.totalOwnMb} MB** (${verdict} the ${BUDGET_MB} MB budget; resident ${m.totalResidentMb} MB). ${parts}`,
  );
}
lines.push("", "Memory is each process's own share (PSS on Linux, private bytes on Windows, footprint on macOS); CI renders without a GPU.");
console.log(lines.join("\n"));
