# banyan desktop

Electron shell for macOS, Windows and Linux. It spawns the Python backend as a **sidecar**
(PyInstaller build of the `banyan` package, including the exported frontend) on a loopback port
and points a sandboxed Electron window at it.

> Status: design phase. Architecture, start-up flow, platform targets, packaging and signing are
> in [`docs/13-部署与客户端.md`](../docs/13-部署与客户端.md#4-桌面客户端macos--windows--linux);
> the milestone is P2 in [`docs/12-路线图.md`](../docs/12-路线图.md).

Planned layout:

```
desktop/
├── package.json            # electron, electron-builder, electron-updater (pnpm)
├── electron-builder.yml    # extraResources → sidecar/; dmg + zip, nsis, AppImage + deb; publish: github
├── src/                    # main process (TypeScript): window, tray, notifications, updater, sidecar lifecycle
├── resources/sidecar/      # PyInstaller onedir output, generated at build time, not committed
├── build/                  # icons
└── README.md
```

The window gets no Node access: `contextIsolation` and `sandbox` on, `nodeIntegration` off, no
preload. It may only navigate to the sidecar's loopback origin; every other link opens in the
system browser.

Build with `scripts/build-desktop.sh` (PyInstaller on each platform's own runner → copy into
`resources/sidecar/` → `electron-builder`).
