import type { Locale } from "@/lib/i18n/messages";
import { platformName, type CropMeta, type CropPreset, type Material, type Platform } from "@/lib/queries";

/** Static raster formats supported by `POST /api/v1/materials/{id}/crop` (docs/07 §3.1). */
export const CROPPABLE_MIMES: ReadonlySet<string> = new Set(["image/jpeg", "image/png", "image/webp"]);

/** Only static JPEG, PNG and WebP image files can be cropped; video/audio/GIF/text cannot. */
export function isCroppableImage(material: Material): boolean {
  return material.kind === "image" && material.has_file && Boolean(material.mime && CROPPABLE_MIMES.has(material.mime));
}

export interface PixelRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export type CornerHandle = "nw" | "ne" | "sw" | "se";

export function clamp(value: number, min: number, max: number): number {
  if (max < min) return min;
  return Math.min(max, Math.max(min, value));
}

/**
 * Largest rectangle inside `sourceW × sourceH` matching `ratioW:ratioH`, anchored at
 * `(focalX, focalY)` in `[0, 1]`. Mirrors `backend/banyan/media.py:compute_ratio_box`.
 */
export function computeMaxRatioBox(
  sourceW: number,
  sourceH: number,
  ratioW: number,
  ratioH: number,
  focalX = 0.5,
  focalY = 0.5,
): PixelRect {
  if (sourceW < 1 || sourceH < 1 || ratioW < 1 || ratioH < 1) {
    return { x: 0, y: 0, width: Math.max(1, sourceW), height: Math.max(1, sourceH) };
  }
  const fx = clamp(focalX, 0, 1);
  const fy = clamp(focalY, 0, 1);
  if (sourceW * ratioH > sourceH * ratioW) {
    const height = sourceH;
    const width = Math.max(1, Math.min(sourceW, Math.round((sourceH * ratioW) / ratioH)));
    const x = clamp(Math.round(fx * sourceW - width / 2), 0, sourceW - width);
    return { x, y: 0, width, height };
  }
  const width = sourceW;
  const height = Math.max(1, Math.min(sourceH, Math.round((sourceW * ratioH) / ratioW)));
  const y = clamp(Math.round(fy * sourceH - height / 2), 0, sourceH - height);
  return { x: 0, y, width, height };
}

/** Round and clamp a pixel rectangle so it is guaranteed valid inside `[0, sourceW] × [0, sourceH]`. */
export function toSafePixelBox(box: PixelRect, sourceW: number, sourceH: number): PixelRect {
  const width = clamp(Math.round(box.width), 1, Math.max(1, sourceW));
  const height = clamp(Math.round(box.height), 1, Math.max(1, sourceH));
  const x = clamp(Math.round(box.x), 0, Math.max(0, sourceW - width));
  const y = clamp(Math.round(box.y), 0, Math.max(0, sourceH - height));
  return { x, y, width, height };
}

/** True when `box` matches the full max-area crop size for `ratioW:ratioH` (not zoomed in). */
export function isMaxRatioBox(
  box: PixelRect,
  sourceW: number,
  sourceH: number,
  ratioW: number,
  ratioH: number,
): boolean {
  const maxBox = computeMaxRatioBox(sourceW, sourceH, ratioW, ratioH, 0.5, 0.5);
  return Math.abs(Math.round(box.width) - maxBox.width) <= 1 && Math.abs(Math.round(box.height) - maxBox.height) <= 1;
}

/** Move `box` by `(dx, dy)` pixels while staying inside `[0, sourceW] × [0, sourceH]`. */
export function moveBox(box: PixelRect, dx: number, dy: number, sourceW: number, sourceH: number): PixelRect {
  return {
    x: clamp(box.x + dx, 0, Math.max(0, sourceW - box.width)),
    y: clamp(box.y + dy, 0, Math.max(0, sourceH - box.height)),
    width: box.width,
    height: box.height,
  };
}

/** Center `box` on `(cx, cy)` pixels while keeping its current size and staying in bounds. */
export function centerBoxAt(box: PixelRect, cx: number, cy: number, sourceW: number, sourceH: number): PixelRect {
  return {
    x: clamp(cx - box.width / 2, 0, Math.max(0, sourceW - box.width)),
    y: clamp(cy - box.height / 2, 0, Math.max(0, sourceH - box.height)),
    width: box.width,
    height: box.height,
  };
}

/** Resize `start` from a corner handle, locking `aspect = ratioW / ratioH` when provided. */
export function resizeBox(
  start: PixelRect,
  handle: CornerHandle,
  dx: number,
  dy: number,
  sourceW: number,
  sourceH: number,
  aspect: number | null,
): PixelRect {
  const isWest = handle === "nw" || handle === "sw";
  const isNorth = handle === "nw" || handle === "ne";
  const anchorX = isWest ? start.x + start.width : start.x;
  const anchorY = isNorth ? start.y + start.height : start.y;
  const maxW = isWest ? anchorX : sourceW - anchorX;
  const maxH = isNorth ? anchorY : sourceH - anchorY;
  const rawW = isWest ? start.width - dx : start.width + dx;
  const rawH = isNorth ? start.height - dy : start.height + dy;
  const minEdge = Math.min(24, sourceW, sourceH);

  let width: number;
  let height: number;
  if (aspect !== null && aspect > 0) {
    const maxAllowedW = Math.max(1, Math.min(maxW, maxH * aspect));
    const minAllowedW = Math.min(maxAllowedW, Math.max(minEdge, minEdge * aspect));
    const wFromX = rawW;
    const wFromY = rawH * aspect;
    const chosen = Math.abs(rawW - start.width) >= Math.abs(rawH - start.height) * aspect ? wFromX : wFromY;
    width = clamp(chosen, minAllowedW, maxAllowedW);
    height = width / aspect;
  } else {
    width = clamp(rawW, Math.min(minEdge, maxW), maxW);
    height = clamp(rawH, Math.min(minEdge, maxH), maxH);
  }

  return {
    x: clamp(isWest ? anchorX - width : anchorX, 0, Math.max(0, sourceW - width)),
    y: clamp(isNorth ? anchorY - height : anchorY, 0, Math.max(0, sourceH - height)),
    width,
    height,
  };
}

/** Parse positive integer ratio inputs (1..100). */
export function parseCustomRatio(wText: string, hText: string): { w: number; h: number } | null {
  if (!/^\d+$/.test(wText.trim()) || !/^\d+$/.test(hText.trim())) return null;
  const w = Number(wText.trim());
  const h = Number(hText.trim());
  if (!Number.isInteger(w) || !Number.isInteger(h) || w < 1 || h < 1 || w > 100 || h > 100) return null;
  return { w, h };
}

export function presetLabel(preset: CropPreset, locale: Locale): string {
  return locale === "zh-CN" ? preset.label_zh : preset.label_en;
}

/**
 * Strip a leading platform name from a preset label when it is already shown under that platform's
 * section heading, e.g. `"小红书 竖图 / 封面 (3:4)"` → `"竖图 / 封面"`.
 */
export function shortPresetLabel(preset: CropPreset, platform: Platform | undefined, locale: Locale): string {
  let text = presetLabel(preset, locale);
  const name = platform ? platformName(platform, preset.platform_code, locale) : "";
  if (name && text.startsWith(name)) text = text.slice(name.length).trim();
  const suffix = `(${preset.ratio})`;
  if (text.endsWith(suffix)) text = text.slice(0, -suffix.length).trim();
  return text || preset.ratio;
}

/** Concise badge text for a cropped material card, e.g. `"小红书 · 3:4"` or `"3:4"`. */
export function cropBadgeText(
  cropMeta: CropMeta | null | undefined,
  platforms: readonly Platform[] | undefined,
  locale: Locale,
): string | null {
  if (!cropMeta) return null;
  const platform = cropMeta.platform ? platforms?.find((p) => p.code === cropMeta.platform) : undefined;
  const name = cropMeta.platform ? platformName(platform, cropMeta.platform, locale) : null;
  const parts = [name, cropMeta.ratio].filter(Boolean);
  return parts.length ? parts.join(" · ") : null;
}
