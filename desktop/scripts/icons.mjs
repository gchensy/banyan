// Renders the app and tray icons from the Banyan mark (web/app/icon.svg) with Electron's own
// Chromium: `pnpm exec electron scripts/icons.mjs`. The PNGs are committed; rerun after changing the mark.
import { writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { BrowserWindow, app } from "electron";

const here = path.dirname(fileURLToPath(import.meta.url));
const out = (name) => path.join(here, "..", name);

const glyph = (color) => `
  <path d="M6.5 14.5 C 8 8.5, 24 8.5, 25.5 14.5 Z" fill="${color}"/>
  <path d="M16 14.5 V 24.5 M10.5 14.5 V 24.5 M21.5 14.5 V 24.5" stroke="${color}" stroke-width="2" stroke-linecap="round"/>
  <path d="M8 24.5 H 24" stroke="${color}" stroke-opacity="0.4" stroke-width="1.6" stroke-linecap="round"/>`;

// The full mark, inset a little so it sits on the platform icon grids (macOS draws no plate of its own).
const mark = (inset) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${-inset} ${-inset} ${32 + 2 * inset} ${32 + 2 * inset}">
  <defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%" stop-color="#2b7fff"/><stop offset="100%" stop-color="#1447e6"/>
  </linearGradient></defs>
  <rect width="32" height="32" rx="9" fill="url(#bg)"/>${glyph("white")}</svg>`;
// macOS menu bar: the glyph alone, black on transparent; the system tints it (a template image).
const template = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="4 5.25 24 24">${glyph("black")}</svg>`;

const icons = [
  ["build/icon.png", mark(3), 1024],
  ["assets/icon.png", mark(0), 256],
  ["assets/tray.png", mark(0), 32],
  ["assets/tray@2x.png", mark(0), 64],
  ["assets/trayTemplate.png", template, 18],
  ["assets/trayTemplate@2x.png", template, 36],
];

app.whenReady().then(async () => {
  const win = new BrowserWindow({ show: false });
  await win.loadURL("data:text/html,<canvas></canvas>");
  for (const [file, svg, size] of icons) {
    const dataUrl = await win.webContents.executeJavaScript(`new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = ${size};
        canvas.getContext("2d").drawImage(image, 0, 0, ${size}, ${size});
        resolve(canvas.toDataURL("image/png"));
      };
      image.onerror = reject;
      image.src = "data:image/svg+xml;base64," + ${JSON.stringify(Buffer.from(svg).toString("base64"))};
    })`);
    writeFileSync(out(file), Buffer.from(dataUrl.split(",")[1], "base64"));
    console.log(`${file} ${size}px`);
  }
  app.quit();
});
