// The window and its session (docs/13 §4.1, docs/11 §5). The page gets no Node, no preload and no IPC:
// it is the same static export the Docker image serves, and it only ever talks HTTP to the sidecar.
import { BrowserWindow, type Session, nativeTheme, shell } from "electron";

import { ACTION_SCHEME, type Action, isShellPage } from "./pages";
import { asset } from "./paths";

export const SECRET_HEADER = "X-Banyan-Desktop-Secret";

function sameOrigin(url: string, origin: string): boolean {
  try {
    return new URL(url).origin === origin;
  } catch {
    return false;
  }
}

/** The system browser, and only for web pages: never file:, javascript:, or an app's custom scheme. */
export function openExternal(url: string): void {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") void shell.openExternal(parsed.toString());
  } catch {
    // not a URL
  }
}

/**
 * Adds the launch secret to the window's own requests to the sidecar, from the main process, so the
 * page's scripts never see it. "Own" means sent by one of our windows, and started either by the
 * browser itself (the navigation we load) or by a page of the sidecar's origin; a request a foreign
 * frame inside the window might make gets nothing (the backend also refuses those, by Sec-Fetch-Site).
 */
export function attachSecret(session: Session, origin: string, secret: string, ours: (id: number) => boolean): void {
  const { hostname, port } = new URL(origin);
  session.webRequest.onBeforeSendHeaders({ urls: [`http://${hostname}:${port}/*`] }, (details, callback) => {
    const headers = details.requestHeaders;
    const fromUs = details.webContentsId !== undefined && ours(details.webContentsId);
    const initiator = details.initiatorOrigin;
    if (fromUs && sameOrigin(details.url, origin) && (initiator === undefined || initiator === origin)) {
      headers[SECRET_HEADER] = secret;
    }
    callback({ requestHeaders: headers });
  });
}

/** Grants the page the one permission the UI uses (copying to the clipboard), and nothing else. */
export function restrictPermissions(session: Session, origin: () => string | undefined): void {
  const allowed = new Set(["clipboard-sanitized-write", "fullscreen"]);
  session.setPermissionRequestHandler((_contents, permission, callback, details) => {
    callback(allowed.has(permission) && sameOrigin(details.requestingUrl, origin() ?? "null"));
  });
  session.setPermissionCheckHandler((_contents, permission, requestingOrigin) => {
    return allowed.has(permission) && sameOrigin(requestingOrigin, origin() ?? "null");
  });
}

export interface WindowHooks {
  origin: () => string | undefined;
  onAction: (action: Action) => void;
}

export function createWindow(hooks: WindowHooks, devTools: boolean): BrowserWindow {
  const win = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    show: false,
    title: "Banyan",
    backgroundColor: nativeTheme.shouldUseDarkColors ? "#0b0b0c" : "#ffffff",
    autoHideMenuBar: true,
    icon: process.platform === "linux" ? asset("icon.png") : undefined,
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      nodeIntegrationInSubFrames: false,
      webviewTag: false,
      spellcheck: false,
      devTools,
    },
  });
  const contents = win.webContents;

  // Only the sidecar's origin. Links elsewhere ("open the publish page") go to the system browser.
  contents.on("will-navigate", (event) => {
    const url = event.url;
    if (url.startsWith(ACTION_SCHEME)) {
      event.preventDefault();
      // Only the shell's own pages may ask for these; the UI has no business quitting the app.
      if (isShellPage(contents.getURL())) hooks.onAction(url.slice(ACTION_SCHEME.length) as Action);
      return;
    }
    const origin = hooks.origin();
    if (origin && sameOrigin(url, origin)) return;
    event.preventDefault();
    openExternal(url);
  });
  contents.on("will-redirect", (event) => {
    const origin = hooks.origin();
    if (!event.isMainFrame || (origin && sameOrigin(event.url, origin))) return;
    event.preventDefault();
  });
  // New windows never open inside the app.
  contents.setWindowOpenHandler(({ url }) => {
    openExternal(url);
    return { action: "deny" };
  });
  contents.on("will-attach-webview", (event) => event.preventDefault());
  win.once("ready-to-show", () => win.show());
  return win;
}
