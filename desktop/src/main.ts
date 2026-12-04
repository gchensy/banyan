// Banyan's desktop shell: the Electron main process (docs/13 §4). It starts the Python sidecar on a
// loopback port, signs its own window in with a per-launch secret, and keeps a tray icon with what
// waits for the user. The window is the same static UI the Docker image serves, with no Node in it.
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { type BrowserWindow, Menu, Notification, app, session, shell } from "electron";

import { KeychainError, type Keys, loadKeys } from "./keys";
import { type Action, diagnosticsPage, isShellPage, startingPage } from "./pages";
import { dataDir, ensureWritable, logsDir, useDataDirForChromium } from "./paths";
import { Sidecar, StartError, choosePort } from "./sidecar";
import { runSmoke, writeFailure } from "./smoke";
import { t } from "./strings";
import { TrayController } from "./tray";
import { installNow, startUpdater } from "./updater";
import { Watcher } from "./watch";
import { attachSecret, createWindow, openExternal, restrictPermissions } from "./window";

const APP_ID = "com.gchensy.banyan";
// Docs/13 §4.2: a start that takes longer than this shows "starting" rather than nothing.
const SLOW_START_MS = 5_000;
const smokeReport = process.env.BANYAN_DESKTOP_SMOKE;
const devTools = !app.isPackaged || Boolean(process.env.BANYAN_DESKTOP_DEVTOOLS);

type State = { kind: "starting" } | { kind: "running" } | { kind: "failed"; reason: string };

let state: State = { kind: "starting" };
let win: BrowserWindow | undefined;
let tray: TrayController | undefined;
let sidecar: Sidecar | undefined;
let watcher: Watcher | undefined;
let quitting = false;

app.enableSandbox();
useDataDirForChromium();
if (process.platform === "win32") app.setAppUserModelId(APP_ID);

if (!app.requestSingleInstanceLock()) {
  // Another Banyan owns this data folder; it shows its window (second-instance) and this one leaves.
  app.quit();
} else {
  app.on("second-instance", () => showWindow());
  app.on("activate", () => showWindow()); // the Dock icon on macOS
  // Closing the window leaves the tray: no window, no renderer, nothing hidden.
  app.on("window-all-closed", () => watcher?.refresh());
  app.on("web-contents-created", (_event, contents) => {
    contents.on("will-attach-webview", (event) => event.preventDefault());
  });
  app.on("before-quit", (event) => {
    if (quitting) return;
    // Stop the sidecar cleanly first, then quit for real.
    event.preventDefault();
    quitting = true;
    void stopAll().finally(() => app.quit());
  });
  void app.whenReady().then(start);
}

async function start(): Promise<void> {
  Menu.setApplicationMenu(
    Menu.buildFromTemplate([
      { role: process.platform === "darwin" ? "appMenu" : "fileMenu" },
      { role: "editMenu" },
      { role: "viewMenu" },
      { role: "windowMenu" },
    ]),
  );
  restrictPermissions(session.defaultSession, () => sidecar?.origin);
  tray = new TrayController({
    open: (route) => showWindow(route),
    openLogs: () => void shell.openPath(logsDir()),
    openData: () => void shell.openPath(dataDir()),
    quit: () => app.quit(),
  });
  if (!smokeReport) {
    startUpdater(
      {
        available: (version, url) => {
          const open = (): void => openExternal(url);
          tray?.setUpdate({ label: t().updateAvailable(version), click: open });
          notify(t().updateAvailable(version), t().updateAvailableBody(version), open);
        },
        downloaded: (version) => {
          tray?.setUpdate({ label: t().updateReady(version), click: restartToUpdate });
          notify(t().updateReady(version), t().updateReadyBody(version), restartToUpdate);
        },
      },
      shellLog,
    );
  }
  await launch();
}

function restartToUpdate(): void {
  if (quitting) return;
  // Stop the sidecar first and mark quitting so before-quit lets quitAndInstall() proceed.
  quitting = true;
  void stopAll().finally(() => installNow());
}

async function launch(): Promise<void> {
  if (quitting) return;
  setState({ kind: "starting" });
  if (win && !win.isDestroyed()) load(win);
  await sidecar?.stop(); // a retry: the old one must let go of the port and the database first
  if (quitting) return;
  let keys: Keys;
  try {
    ensureWritable();
  } catch {
    return fail(t().reasons.notWritable(dataDir()));
  }
  try {
    keys = await loadKeys(dataDir(), shellLog);
  } catch (error) {
    shellLog(`keys: ${String(error)}`);
    return fail(error instanceof KeychainError ? t().reasons.keychain : String(error));
  }
  if (quitting) return;

  const port = await choosePort();
  if (quitting) return;

  const secret = randomBytes(32).toString("base64url");
  const current = new Sidecar({
    port,
    dataDir: dataDir(),
    logFile: path.join(logsDir(), "sidecar.log"),
    secret,
    keyEnv: keys.store === "keychain" ? keys.env : {},
  });
  sidecar = current;
  attachSecret(session.defaultSession, current.origin, secret, (id) => win !== undefined && !win.isDestroyed() && win.webContents.id === id);
  current.onUnexpectedExit = (reason) => {
    if (!quitting && sidecar === current && state.kind === "running") fail(reason);
  };

  const slow = setTimeout(() => showWindow(), SLOW_START_MS);
  try {
    current.start();
    await current.waitHealthy();
  } catch (error) {
    if (quitting) return;
    return fail(error instanceof StartError ? error.message : String(error));
  } finally {
    clearTimeout(slow);
  }
  if (quitting) {
    await current.stop();
    return;
  }

  setState({ kind: "running" });
  if (keys.store === "file" && keys.created) notify(t().keysOnDiskTitle, t().keysOnDiskBody(keys.path));
  watcher = new Watcher(current.origin, secret, {
    pending: (count) => tray?.setPending(count),
    publishReady: (title, waiting) => notify(t().readyTitle, t().readyBody(title, waiting), "/publish"),
    accountExpired: (name, platform) => notify(t().expiredTitle, t().expiredBody(name, platform), "/accounts"),
  });
  watcher.start();
  showWindow();
  if (smokeReport && win) void runSmoke(smokeReport, win, () => sidecar?.pid, stopAll);
}

function fail(reason: string): void {
  if (quitting) return;
  shellLog(`not running: ${reason}`);
  watcher?.stop();
  watcher = undefined;
  void sidecar?.stop();
  setState({ kind: "failed", reason });
  // A diagnostics page rather than a blank window or silence (docs/13 §4.2).
  showWindow();
  if (smokeReport) {
    writeFailure(smokeReport, reason);
    void stopAll().finally(() => app.exit(1));
  }
}

function setState(next: State): void {
  state = next;
  tray?.setStatus(next.kind);
}

async function stopAll(): Promise<void> {
  watcher?.stop();
  await sidecar?.stop();
}

function onAction(action: Action): void {
  if (action === "retry" && state.kind === "failed") void launch();
  else if (action === "logs") void shell.openPath(logsDir());
  else if (action === "quit") app.quit();
}

/** Opens (or brings back) the window, showing whatever matches the state; `route` is a UI path. */
function showWindow(route?: string): void {
  if (!app.isReady() || quitting) return;
  if (!win || win.isDestroyed()) {
    win = createWindow({ origin: () => sidecar?.origin, onAction }, devTools);
    win.on("closed", () => (win = undefined));
    load(win, route);
    return;
  }
  const onShellPage = isShellPage(win.webContents.getURL());
  if (route !== undefined || state.kind !== "running" || onShellPage) load(win, route);
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function load(target: BrowserWindow, route = "/"): void {
  const url =
    state.kind === "running" && sidecar
      ? sidecar.origin + route
      : state.kind === "failed"
        ? diagnosticsPage(state.reason, sidecar?.logFile ?? path.join(logsDir(), "sidecar.log"))
        : startingPage();
  // A newer load cancels an older one; that rejection is expected.
  target.loadURL(url).catch(() => {});
}

function notify(title: string, body: string, onClick?: string | (() => void)): void {
  if (!Notification.isSupported()) return;
  const notification = new Notification({ title, body });
  if (typeof onClick === "string") notification.on("click", () => showWindow(onClick));
  else if (onClick) notification.on("click", onClick);
  notification.show();
}

/** The shell's own log (update checks, start-up failures), next to the sidecar's. */
function shellLog(line: string): void {
  try {
    fs.mkdirSync(logsDir(), { recursive: true });
    fs.appendFileSync(path.join(logsDir(), "shell.log"), `${new Date().toISOString()} ${line}\n`);
  } catch {
    // nowhere to write; nothing else to do
  }
}
