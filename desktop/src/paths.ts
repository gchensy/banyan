import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import { app } from "electron";

export const PRODUCT = "Banyan";

/**
 * Where the database, media and logs live (docs/13 §4.1): never a roaming or config directory.
 * `BANYAN_DESKTOP_DATA_DIR` overrides it, for trying a build without touching real data.
 */
export function dataDir(): string {
  const override = process.env.BANYAN_DESKTOP_DATA_DIR;
  if (override) return path.resolve(override);
  const home = os.homedir();
  switch (process.platform) {
    case "darwin":
      return path.join(home, "Library", "Application Support", PRODUCT);
    case "win32":
      return path.join(process.env.LOCALAPPDATA || path.join(home, "AppData", "Local"), PRODUCT);
    default:
      return path.join(process.env.XDG_DATA_HOME || path.join(home, ".local", "share"), PRODUCT);
  }
}

export function logsDir(): string {
  return path.join(dataDir(), "logs");
}

/**
 * Chromium's profile (cookies, cache) goes under the data directory too, in `shell/`, so that
 * everything Banyan keeps is in one folder and nothing lands in `%APPDATA%`, which roams. Must run
 * before `ready`; the single-instance lock lives there, so a different data directory is a
 * different instance.
 */
export function useDataDirForChromium(): void {
  app.setPath("userData", path.join(dataDir(), "shell"));
  app.setAppLogsPath(logsDir());
}

/** Creates the data and logs folders and proves they are writable; throws if not. */
export function ensureWritable(): void {
  for (const dir of [dataDir(), logsDir()]) {
    fs.mkdirSync(dir, { recursive: true });
    fs.accessSync(dir, fs.constants.W_OK);
  }
}

/** Files shipped inside the app (icons for the tray). */
export function asset(name: string): string {
  return path.join(app.getAppPath(), "assets", name);
}
