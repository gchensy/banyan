// `BANYAN_DESKTOP_SMOKE=<report.json>`: what CI runs on each built app (docs/13 §4.4). Waits for the
// UI, checks that the window is signed in, saves a screenshot (window.png), measures memory with the window open and again with only
// the tray left (the budget of docs/13 §1.1), writes the numbers and quits.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { BrowserWindow, app, webContents } from "electron";

const SETTLE_MS = 20_000;

/**
 * A process's own share of memory, in MB: what the OS's own monitor shows, not the resident size,
 * which counts Chromium's shared pages once per process. Linux: PSS; Windows: private bytes; macOS:
 * the physical footprint (Activity Monitor's "Memory").
 */
function ownMb(pid: number): number | null {
  try {
    if (process.platform === "linux") {
      const match = /^Pss:\s+(\d+) kB/m.exec(fs.readFileSync(`/proc/${pid}/smaps_rollup`, "utf8"));
      return match ? Number(match[1]) / 1024 : null;
    }
    if (process.platform === "darwin") {
      const text = execFileSync("footprint", ["-p", String(pid)], { encoding: "utf8" });
      const match = /Footprint:\s+([\d.]+)\s*(KB|MB|GB)/i.exec(text);
      if (!match) return null;
      const unit = match[2]!.toUpperCase();
      return Number(match[1]) * (unit === "GB" ? 1024 : unit === "KB" ? 1 / 1024 : 1);
    }
    const bytes = execFileSync("powershell", ["-NoProfile", "-Command", `(Get-Process -Id ${pid}).PrivateMemorySize64`], {
      encoding: "utf8",
    });
    return Number(bytes.trim()) / 1024 / 1024;
  } catch {
    return null;
  }
}

/** Resident size, in MB, for comparison with the numbers people usually quote. */
function residentMb(pid: number): number | null {
  try {
    if (process.platform === "linux") {
      const match = /VmRSS:\s+(\d+) kB/.exec(fs.readFileSync(`/proc/${pid}/status`, "utf8"));
      return match ? Number(match[1]) / 1024 : null;
    }
    if (process.platform === "darwin") {
      return Number(execFileSync("ps", ["-o", "rss=", "-p", String(pid)], { encoding: "utf8" }).trim()) / 1024;
    }
    const bytes = execFileSync("powershell", ["-NoProfile", "-Command", `(Get-Process -Id ${pid}).WorkingSet64`], {
      encoding: "utf8",
    });
    return Number(bytes.trim()) / 1024 / 1024;
  } catch {
    return null;
  }
}

function measure(sidecarPid: number | undefined): Record<string, unknown> {
  const processes: { type: string; pid: number }[] = app.getAppMetrics().map((metric) => ({ type: metric.type, pid: metric.pid }));
  if (sidecarPid !== undefined) processes.push({ type: "Sidecar", pid: sidecarPid });
  const rows = processes.map(({ type, pid }) => ({
    type,
    ownMb: Math.round(ownMb(pid) ?? NaN),
    residentMb: Math.round(residentMb(pid) ?? NaN),
  }));
  const sum = (pick: (row: (typeof rows)[number]) => number, only?: string): number =>
    rows.filter((row) => (only ? row.type === only : true)).reduce((total, row) => total + (Number.isNaN(pick(row)) ? 0 : pick(row)), 0);
  return {
    totalOwnMb: sum((row) => row.ownMb),
    sidecarOwnMb: sum((row) => row.ownMb, "Sidecar"),
    totalResidentMb: sum((row) => row.residentMb),
    processes: rows,
  };
}

/** The app could not start: still leave a report saying why, for CI to show. */
export function writeFailure(report: string, reason: string): void {
  const result = { platform: process.platform, arch: process.arch, version: app.getVersion(), ok: false, error: reason };
  fs.writeFileSync(report, `${JSON.stringify(result, null, 2)}\n`);
}

export async function runSmoke(
  report: string,
  win: BrowserWindow,
  sidecarPid: () => number | undefined,
  stop: () => Promise<void>,
): Promise<void> {
  const result: Record<string, unknown> = { platform: process.platform, arch: process.arch, version: app.getVersion() };
  try {
    await sleep(SETTLE_MS);
    result.path = await win.webContents.executeJavaScript("location.pathname");
    // The page's own fetch: the shell adds the secret, the backend hands out the session cookie.
    result.me = await win.webContents.executeJavaScript(
      "fetch('/api/v1/auth/me').then(async (r) => ({ status: r.status, user: r.ok ? (await r.json()).user.username : null }))",
    );
    // What the window shows, for a person to look at (CI keeps it with the report).
    fs.writeFileSync(path.join(path.dirname(report), "window.png"), (await win.webContents.capturePage()).toPNG());
    result.windowOpen = measure(sidecarPid());
    win.close();
    await sleep(SETTLE_MS);
    result.trayOnly = measure(sidecarPid());
    // Docs/13 §1.1: with the window closed, nothing of it may stay behind.
    result.leftAfterClose = {
      windows: BrowserWindow.getAllWindows().length,
      webContents: webContents.getAllWebContents().map((contents) => `${contents.getType()} ${contents.getURL().slice(0, 60)}`),
    };
    const me = result.me as { status: number };
    const left = result.leftAfterClose as { windows: number; webContents: string[] };
    result.ok = me.status === 200 && result.path !== "/login" && left.windows === 0 && left.webContents.length === 0;
  } catch (error) {
    result.ok = false;
    result.error = String(error);
  }
  fs.writeFileSync(report, `${JSON.stringify(result, null, 2)}\n`);
  await stop();
  app.exit(result.ok ? 0 : 1);
}
