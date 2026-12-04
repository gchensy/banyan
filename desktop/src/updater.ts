// Updates from GitHub Releases (docs/13 §4.3, docs/11 §5). Only a build signed by the OS vendor's
// scheme installs an update by itself: macOS then checks the Developer ID signature, and on Windows
// electron-updater checks the installer's Authenticode publisher. An unsigned build would install
// whatever the release holds, so unsigned builds, and Linux, only say that a new version exists.
import fs from "node:fs";
import path from "node:path";

import { app } from "electron";
import { autoUpdater } from "electron-updater";

const FIRST_CHECK_MS = 60_000;
const CHECK_EVERY_MS = 24 * 60 * 60_000;
const RELEASES = "https://github.com/gchensy/banyan/releases";

/** Set by scripts/build-desktop.sh when the build was signed with a real certificate. */
function signedBuild(): boolean {
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(app.getAppPath(), "package.json"), "utf8")) as {
      banyanSigned?: boolean | string;
    };
    return manifest.banyanSigned === true || String(manifest.banyanSigned) === "true";
  } catch {
    return false;
  }
}

export interface UpdateEvents {
  /** A newer version exists; the user downloads it from this page. */
  available: (version: string, url: string) => void;
  /** Downloaded and verified; it installs on quit, or now with `installNow`. */
  downloaded: (version: string) => void;
}

export function installNow(): void {
  autoUpdater.quitAndInstall();
}

export function startUpdater(events: UpdateEvents, log: (line: string) => void): void {
  if (!app.isPackaged || process.env.BANYAN_DESKTOP_NO_UPDATES) return;
  const install = signedBuild() && process.platform !== "linux";
  autoUpdater.autoDownload = install;
  autoUpdater.autoInstallOnAppQuit = install;
  autoUpdater.logger = { info: log, warn: log, error: log, debug: () => {} };
  let notifiedVersion: string | undefined;
  autoUpdater.on("update-available", (info) => {
    if (install || info.version === notifiedVersion) return;
    notifiedVersion = info.version;
    events.available(info.version, `${RELEASES}/tag/v${encodeURIComponent(info.version)}`);
  });
  autoUpdater.on("update-downloaded", (info) => events.downloaded(info.version));
  autoUpdater.on("error", (error) => log(`update check failed: ${String(error)}`));
  const check = (): void => {
    // Rejection is already logged by the `error` event listener above.
    autoUpdater.checkForUpdates().catch(() => {});
  };
  setTimeout(check, FIRST_CHECK_MS);
  setInterval(check, CHECK_EVERY_MS);
}
