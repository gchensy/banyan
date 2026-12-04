// The tray (menu bar on macOS): what waits for the user, and the way back into the app once the
// window is closed (docs/13 §4.3). Closing the window leaves only this, never a hidden renderer.
import { Menu, type MenuItemConstructorOptions, Tray, app, nativeImage } from "electron";

import { asset } from "./paths";
import { t } from "./strings";

export type Status = "starting" | "running" | "failed";

export interface TrayActions {
  open: (path?: string) => void;
  openLogs: () => void;
  openData: () => void;
  quit: () => void;
}

export interface UpdateItem {
  label: string;
  click: () => void;
}

export class TrayController {
  private readonly tray: Tray;
  private status: Status = "starting";
  private pending = 0;
  private update: UpdateItem | undefined;

  constructor(private readonly actions: TrayActions) {
    const mac = process.platform === "darwin";
    const image = nativeImage.createFromPath(asset(mac ? "trayTemplate.png" : "tray.png"));
    if (mac) image.setTemplateImage(true);
    this.tray = new Tray(image);
    // A click opens the window on Windows and Linux; macOS shows the menu, as menu bar items do.
    if (!mac) this.tray.on("click", () => actions.open());
    this.render();
  }

  setStatus(status: Status): void {
    this.status = status;
    if (status !== "running") this.pending = 0;
    this.render();
  }

  setPending(count: number): void {
    if (count === this.pending) return;
    this.pending = count;
    this.render();
  }

  setUpdate(item: UpdateItem | undefined): void {
    this.update = item;
    this.render();
  }

  private render(): void {
    const s = t();
    const summary =
      this.status === "starting" ? s.starting : this.status === "failed" ? s.failedTray : this.pending > 0 ? s.waiting(this.pending) : s.nothingWaiting;
    this.tray.setToolTip(`Banyan — ${summary}`);
    if (process.platform === "darwin") this.tray.setTitle(this.pending > 0 ? String(this.pending) : "");
    app.setBadgeCount(this.pending); // the Dock on macOS, the launcher on some Linux desktops

    const items: MenuItemConstructorOptions[] = [
      { label: s.open, click: () => this.actions.open() },
      {
        label: summary,
        enabled: this.status === "running" && this.pending > 0,
        click: () => this.actions.open("/publish"),
      },
      { type: "separator" },
    ];
    if (this.update) items.push({ label: this.update.label, click: this.update.click }, { type: "separator" });
    items.push(
      { label: s.dataFolder, click: () => this.actions.openData() },
      { label: s.openLogs, click: () => this.actions.openLogs() },
      { type: "separator" },
      { label: s.quit, click: () => this.actions.quit() },
    );
    this.tray.setContextMenu(Menu.buildFromTemplate(items));
  }
}
