# banyan desktop

Electron shell for macOS, Windows and Linux. It spawns the Python backend as a **sidecar**
(PyInstaller build of the `banyan` package, including the exported frontend) on a loopback port
and points a sandboxed Electron window at it. The design is
[`docs/13-部署与客户端.md` §4](../docs/13-部署与客户端.md#4-桌面客户端macos--windows--linux); the
backend's side of it (desktop mode, the launch secret) is `backend/banyan/desktop.py`.

```
desktop/
├── package.json            # electron, electron-builder, electron-updater, esbuild (pnpm)
├── electron-builder.yml    # dmg + zip, nsis, AppImage + deb; app-update.yml for GitHub Releases
├── src/                    # the main process (TypeScript)
│   ├── main.ts             # start-up, failure, quit; single instance
│   ├── sidecar.ts          # port, spawn, health, stop
│   ├── keys.ts             # safeStorage, or the sidecar's own secrets.env without a keychain
│   ├── window.ts           # the sandboxed window, navigation rules, the launch secret header
│   ├── tray.ts · watch.ts  # what waits for the user, polled every two minutes; notifications
│   ├── updater.ts          # installs only on signed builds, else says a version exists
│   ├── pages.ts            # the "starting" and diagnostics pages
│   ├── smoke.ts            # BANYAN_DESKTOP_SMOKE: CI's check of each built app
│   └── strings.ts          # the shell's own words, zh-CN and en
├── sidecar/                # the PyInstaller spec and entry point
├── assets/ · build/        # tray and app icons (scripts/icons.mjs renders them)
├── scripts/                # bundle.mjs (esbuild), icons.mjs, ci-report.mjs, merge-mac-updates.py
├── resources/sidecar/      # PyInstaller output, generated, not committed
└── release/                # installers, generated, not committed
```

The window gets no Node access: `contextIsolation` and `sandbox` on, `nodeIntegration` off, no
preload. It may only navigate to the sidecar's loopback origin; every other link opens in the
system browser. The main process is bundled into one file, so the package carries no `node_modules`.

## Develop

```bash
cd desktop && pnpm install
pnpm start          # bundles src/ and runs Electron
```

`pnpm start` uses `resources/sidecar/` when it has been built (`../scripts/build-desktop.sh
--sidecar-only`), and otherwise runs the backend from source with `uv run` (serving `../web/out`
when that is built). For trying things without touching real data or port 8010:

| Variable | Effect |
| --- | --- |
| `BANYAN_DESKTOP_DATA_DIR` | Another data folder (and so another instance) |
| `BANYAN_DESKTOP_PORT` | Another preferred port than 8010 |
| `BANYAN_DESKTOP_DEVTOOLS=1` | Developer tools in a packaged build (always on in `pnpm start`) |
| `BANYAN_DESKTOP_NO_UPDATES=1` | No update checks |
| `BANYAN_DESKTOP_SMOKE=report.json` | Load, check the window is signed in, screenshot, measure memory, quit |

Checks: `pnpm typecheck`.

## Build

```bash
scripts/build-desktop.sh    # from the repository root: web export → sidecar → installers in desktop/release/
```

PyInstaller cannot cross-compile, so each OS and architecture builds on its own machine;
`.github/workflows/desktop.yml` does all four (macOS arm64 and x64, Windows x64, Linux x64), runs
each built app once, reports installer sizes and memory, and drafts a GitHub release for a `v*` tag.
Signing is optional: with `CSC_LINK` set the build is signed and installs its own updates; without
it, macOS builds are ad-hoc signed and every build only says when a new version is out.

## Installing an unsigned build

- **macOS**: the first launch is blocked. Open *System Settings → Privacy & Security* and choose
  *Open Anyway* (since macOS 15, right-click → Open no longer offers it).
- **Windows**: SmartScreen warns; choose *More info → Run anyway*.
- **Linux**: `sudo apt install ./Banyan-*-linux-amd64.deb`, or make the AppImage executable and run it.

Data lives in `~/Library/Application Support/Banyan`, `%LOCALAPPDATA%\Banyan` or
`~/.local/share/Banyan`; the tray menu opens it, and the logs in it.
