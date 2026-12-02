# banyan desktop

Tauri 2 shell for macOS, Windows and Linux. It spawns the Python backend as a **sidecar**
(PyInstaller build of the `banyan` package, including the exported frontend) on a free loopback
port and points the system WebView at it.

> Status: design phase. Architecture, start-up flow, platform targets, packaging and signing are
> in [`docs/13-部署与客户端.md`](../docs/13-部署与客户端.md#4-桌面客户端macos--windows--linux);
> the milestone is P2 in [`docs/12-路线图.md`](../docs/12-路线图.md).

Planned layout:

```
desktop/
├── src-tauri/            # Rust crate: window, tray, notifications, updater, sidecar lifecycle
│   ├── tauri.conf.json   # bundle.externalBin → binaries/banyan-sidecar-<target-triple>
│   ├── capabilities/     # shell:allow-execute scoped to the sidecar only
│   └── icons/
└── README.md
```

Build with `scripts/build-desktop.sh` (PyInstaller → rename by target triple → `tauri build`).
