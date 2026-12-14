// Renders Desktop (app + tray) and Browser Extension icons from one canonical Banyan mark
// (matching web/app/icon.svg) using Electron's Chromium: `pnpm exec electron scripts/icons.mjs`.
// The generated PNGs are committed; rerun after changing the mark.
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { BrowserWindow, app } from "electron";

const here = path.dirname(fileURLToPath(import.meta.url));
const out = (rel) => path.join(here, "..", rel);

const quadLeaves = (primary, secondary) => `
  <path d="M30 30 V19 C30 14.5 26.5 12 22 12 H15 V19 C15 25.5 20.5 30 30 30 Z" fill="${primary}"/>
  <path d="M34 30 V19 C34 14.5 37.5 12 42 12 H49 V19 C49 25.5 43.5 30 34 30 Z" fill="${secondary}"/>
  <path d="M30 34 V45 C30 49.5 26.5 52 22 52 H15 V45 C15 38.5 20.5 34 30 34 Z" fill="${secondary}"/>
  <path d="M34 34 V45 C34 49.5 37.5 52 42 52 H49 V45 C49 38.5 43.5 34 34 34 Z" fill="${primary}"/>`;

// The full Obsidian + luminous blue mark; inset adds transparent padding for platform icon grids (macOS).
const mark = (inset) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${-inset} ${-inset} ${64 + 2 * inset} ${64 + 2 * inset}">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#27272a"/>
      <stop offset="100%" stop-color="#09090b"/>
    </linearGradient>
    <radialGradient id="sheen" cx="25%" cy="15%" r="70%">
      <stop offset="0%" stop-color="#60a5fa" stop-opacity="0.2"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect x="0.5" y="0.5" width="63" height="63" rx="16" fill="url(#bg)"/>
  <rect x="0.5" y="0.5" width="63" height="63" rx="16" fill="url(#sheen)" stroke="#ffffff" stroke-opacity="0.16" stroke-width="1"/>
  ${quadLeaves("#60a5fa", "#2563eb")}
</svg>`;

// macOS menu bar: monochrome black glyph on transparent; macOS tints it automatically (template image).
const template = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="8 8 48 48">
  <path d="M30 30 V19 C30 14.5 26.5 12 22 12 H15 V19 C15 25.5 20.5 30 30 30 Z" fill="black"/>
  <path d="M34 30 V19 C34 14.5 37.5 12 42 12 H49 V19 C49 25.5 43.5 30 34 30 Z" fill="black" fill-opacity="0.72"/>
  <path d="M30 34 V45 C30 49.5 26.5 52 22 52 H15 V45 C15 38.5 20.5 34 30 34 Z" fill="black" fill-opacity="0.72"/>
  <path d="M34 34 V45 C34 49.5 37.5 52 42 52 H49 V45 C49 38.5 43.5 34 34 34 Z" fill="black"/>
</svg>`;

const linuxHicolorSizes = [16, 24, 32, 48, 64, 128, 256, 512];

const icons = [
  ["build/icon.png", mark(6), 1024],
  // Linux hicolor-icon-theme index.theme stops at 512x512 (1024x1024 is ignored by GNOME/GTK).
  ...linuxHicolorSizes.map((size) => [`build/icons/${size}x${size}.png`, mark(0), size]),
  ["assets/icon.png", mark(0), 256],
  ["assets/tray.png", mark(0), 32],
  ["assets/tray@2x.png", mark(0), 64],
  ["assets/trayTemplate.png", template, 18],
  ["assets/trayTemplate@2x.png", template, 36],
  ["../extension/icons/icon-16.png", mark(0), 16],
  ["../extension/icons/icon-48.png", mark(0), 48],
  ["../extension/icons/icon-128.png", mark(0), 128],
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
    const target = out(file);
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, Buffer.from(dataUrl.split(",")[1], "base64"));
    console.log(`${file} ${size}px`);
  }
  app.quit();
});
