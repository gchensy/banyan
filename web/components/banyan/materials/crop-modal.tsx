"use client";

import { RiCropLine, RiFocus3Line, RiRestartLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type PointerEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { PillTab, PillTabList } from "@/components/base/tabs/pill-tab";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Slider } from "@/components/base/slider/slider";
import { api, errorMessage, materialFileUrl } from "@/lib/api";
import { aspectLabel, parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  useCropPresets,
  usePlatforms,
  type CropPreset,
  type Material,
  type MaterialCropIn,
  type MaterialCropOut,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { ErrorState, Skeleton } from "../ui/states";
import {
  centerBoxAt,
  clamp,
  computeMaxRatioBox,
  isMaxRatioBox,
  moveBox,
  parseCustomRatio,
  resizeBox,
  shortPresetLabel,
  toSafePixelBox,
  type CornerHandle,
  type PixelRect,
} from "./crop-utils";

type CropMode = "preset" | "ratio" | "free";
type OutputFormatChoice = "original" | "jpeg" | "png" | "webp";

const QUICK_CUSTOM_RATIOS: readonly { w: number; h: number }[] = [
  { w: 4, h: 5 },
  { w: 9, h: 16 },
  { w: 2, h: 3 },
  { w: 3, h: 2 },
  { w: 21, h: 9 },
];

const CORNERS: readonly { id: CornerHandle; pos: string; cursor: string }[] = [
  { id: "nw", pos: "-left-1.5 -top-1.5", cursor: "cursor-nwse-resize" },
  { id: "ne", pos: "-right-1.5 -top-1.5", cursor: "cursor-nesw-resize" },
  { id: "sw", pos: "-left-1.5 -bottom-1.5", cursor: "cursor-nesw-resize" },
  { id: "se", pos: "-right-1.5 -bottom-1.5", cursor: "cursor-nwse-resize" },
];

interface DragState {
  kind: "move" | CornerHandle;
  startClientX: number;
  startClientY: number;
  startBox: PixelRect;
  scaleX: number;
  scaleY: number;
}

interface PresetGroup {
  platformCode: string;
  platform: Platform | undefined;
  presets: CropPreset[];
}

function groupPresetsByPlatform(presets: readonly CropPreset[], platforms: readonly Platform[]): PresetGroup[] {
  const byCode = new Map<string, CropPreset[]>();
  for (const preset of presets) {
    const list = byCode.get(preset.platform_code);
    if (list) list.push(preset);
    else byCode.set(preset.platform_code, [preset]);
  }
  const platformByCode = new Map(platforms.map((p) => [p.code, p]));
  const orderedCodes = [
    ...platforms.map((p) => p.code).filter((code) => byCode.has(code)),
    ...[...byCode.keys()].filter((code) => !platformByCode.has(code)),
  ];
  return orderedCodes.map((platformCode) => ({
    platformCode,
    platform: platformByCode.get(platformCode),
    presets: byCode.get(platformCode) ?? [],
  }));
}

/**
 * Interactive platform aspect-ratio cropping dialog (docs/07 §3.1).
 *
 * Loads recommended platform presets from `GET /api/v1/materials/crop-presets`, lets the person
 * pick a preset, a custom aspect ratio, or a free region, drag/resize the crop frame or shift the
 * focal point over the preview, and posts `POST /api/v1/materials/{id}/crop`.
 */
export function CropModal({
  material,
  onClose,
  onCropped,
}: {
  material: Material;
  onClose: () => void;
  onCropped: (created: Material, deduplicated: boolean) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const presetsQuery = useCropPresets();
  const platformsQuery = usePlatforms();

  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number }>(() => ({
    w: material.width && material.width > 0 ? material.width : 0,
    h: material.height && material.height > 0 ? material.height : 0,
  }));
  const [mode, setMode] = useState<CropMode>("preset");
  const [selectedPresetCode, setSelectedPresetCode] = useState<string | null>(null);
  const [customW, setCustomW] = useState("4");
  const [customH, setCustomH] = useState("5");
  const [boxOverride, setBoxOverride] = useState<{ key: string; box: PixelRect } | null>(null);

  const initialTags = material.tags.join(", ");
  const [title, setTitle] = useState("");
  const [tagsInput, setTagsInput] = useState(initialTags);
  const [outputFormat, setOutputFormat] = useState<OutputFormatChoice>("original");
  const [imageError, setImageError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const stageRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<DragState | null>(null);

  const presets = presetsQuery.data ?? [];
  const platforms = platformsQuery.data ?? [];
  const groups = useMemo(() => groupPresetsByPlatform(presets, platforms), [presets, platforms]);

  const activePreset: CropPreset | null = useMemo(() => {
    if (presets.length === 0) return null;
    if (selectedPresetCode) {
      const found = presets.find((p) => p.code === selectedPresetCode);
      if (found) return found;
    }
    return presets[0] ?? null;
  }, [presets, selectedPresetCode]);

  const customRatio = useMemo(() => parseCustomRatio(customW, customH), [customW, customH]);

  const activeRatio = useMemo<{ w: number; h: number } | null>(() => {
    if (mode === "preset") {
      return activePreset ? { w: activePreset.ratio_width, h: activePreset.ratio_height } : null;
    }
    if (mode === "ratio") return customRatio;
    return null;
  }, [mode, activePreset, customRatio]);

  const sourceW = naturalSize.w;
  const sourceH = naturalSize.h;
  const hasImageSize = sourceW > 0 && sourceH > 0;

  // Reset the crop frame automatically whenever the mode, preset, custom ratio, or source size changes.
  const boxKey = `${mode}:${activePreset?.code ?? ""}:${activeRatio ? `${activeRatio.w}:${activeRatio.h}` : "free"}:${sourceW}x${sourceH}`;
  const defaultBox = useMemo<PixelRect>(() => {
    if (!hasImageSize) return { x: 0, y: 0, width: 1, height: 1 };
    if (activeRatio) return computeMaxRatioBox(sourceW, sourceH, activeRatio.w, activeRatio.h, 0.5, 0.5);
    const marginX = Math.round(sourceW * 0.1);
    const marginY = Math.round(sourceH * 0.1);
    return toSafePixelBox(
      { x: marginX, y: marginY, width: sourceW - marginX * 2, height: sourceH - marginY * 2 },
      sourceW,
      sourceH,
    );
  }, [hasImageSize, sourceW, sourceH, activeRatio]);

  const box: PixelRect = boxOverride && boxOverride.key === boxKey ? boxOverride.box : defaultBox;
  const setBox = (next: PixelRect) => setBoxOverride({ key: boxKey, box: next });
  const resetBox = () => setBoxOverride(null);

  const safeBox = useMemo(
    () => (hasImageSize ? toSafePixelBox(box, sourceW, sourceH) : { x: 0, y: 0, width: 0, height: 0 }),
    [box, hasImageSize, sourceW, sourceH],
  );

  // Focal coordinates corresponding to the crop box center in [0, 1], matching media.py:compute_ratio_box.
  const focalX = hasImageSize ? clamp((box.x + box.width / 2) / sourceW, 0, 1) : 0.5;
  const focalY = hasImageSize ? clamp((box.y + box.height / 2) / sourceH, 0, 1) : 0.5;
  const maxOffsetX = Math.max(0, sourceW - box.width);
  const maxOffsetY = Math.max(0, sourceH - box.height);
  const canMoveX = hasImageSize && maxOffsetX > 1;
  const canMoveY = hasImageSize && maxOffsetY > 1;
  const panXPercent = canMoveX ? Math.round((box.x / maxOffsetX) * 100) : 50;
  const panYPercent = canMoveY ? Math.round((box.y / maxOffsetY) * 100) : 50;

  const targetAspect = activeRatio ? activeRatio.w / activeRatio.h : null;
  const canSubmit =
    !busy &&
    !imageError &&
    hasImageSize &&
    ((mode === "preset" && activePreset !== null) || (mode === "ratio" && customRatio !== null) || mode === "free");

  const defaultTitlePreview = useMemo(() => {
    const suffix = activeRatio
      ? `${activeRatio.w}:${activeRatio.h}`
      : hasImageSize
        ? `${safeBox.width}x${safeBox.height}`
        : "";
    const base = material.title.trim() || t("materials.untitled");
    return suffix ? `${base} (${suffix})` : base;
  }, [activeRatio, hasImageSize, safeBox.width, safeBox.height, material.title, t]);

  function startDrag(kind: "move" | CornerHandle, event: PointerEvent<HTMLElement>) {
    if (!hasImageSize || !stageRef.current) return;
    event.preventDefault();
    event.stopPropagation();
    const rect = stageRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = {
      kind,
      startClientX: event.clientX,
      startClientY: event.clientY,
      startBox: box,
      scaleX: sourceW / rect.width,
      scaleY: sourceH / rect.height,
    };
  }

  function onDragMove(event: PointerEvent<HTMLElement>) {
    const drag = dragRef.current;
    if (!drag || !hasImageSize) return;
    event.preventDefault();
    const dx = (event.clientX - drag.startClientX) * drag.scaleX;
    const dy = (event.clientY - drag.startClientY) * drag.scaleY;
    if (drag.kind === "move") {
      setBox(moveBox(drag.startBox, dx, dy, sourceW, sourceH));
    } else {
      setBox(resizeBox(drag.startBox, drag.kind, dx, dy, sourceW, sourceH, targetAspect));
    }
  }

  function endDrag(event: PointerEvent<HTMLElement>) {
    if (!dragRef.current) return;
    dragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function onBackdropPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (!hasImageSize || !stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const px = ((event.clientX - rect.left) / rect.width) * sourceW;
    const py = ((event.clientY - rect.top) / rect.height) * sourceH;
    setBox(centerBoxAt(box, px, py, sourceW, sourceH));
  }

  function onBoxKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!hasImageSize) return;
    const step = Math.max(1, Math.round(Math.min(sourceW, sourceH) * (event.shiftKey ? 0.05 : 0.01)));
    let dx = 0;
    let dy = 0;
    if (event.key === "ArrowLeft") dx = -step;
    else if (event.key === "ArrowRight") dx = step;
    else if (event.key === "ArrowUp") dy = -step;
    else if (event.key === "ArrowDown") dy = step;
    else return;
    event.preventDefault();
    setBox(moveBox(box, dx, dy, sourceW, sourceH));
  }

  function setPanPercent(axis: "x" | "y", percent: number) {
    if (!hasImageSize) return;
    const frac = clamp(percent / 100, 0, 1);
    if (axis === "x") {
      setBox({ ...box, x: clamp(frac * maxOffsetX, 0, maxOffsetX) });
    } else {
      setBox({ ...box, y: clamp(frac * maxOffsetY, 0, maxOffsetY) });
    }
  }

  function centerCurrentBox() {
    if (!hasImageSize) return;
    setBox(centerBoxAt(box, sourceW / 2, sourceH / 2, sourceW, sourceH));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    try {
      const payload: MaterialCropIn = {};
      const finalBox = toSafePixelBox(box, sourceW, sourceH);

      if (mode === "preset" && activePreset) {
        payload.preset = activePreset.code;
        if (isMaxRatioBox(box, sourceW, sourceH, activePreset.ratio_width, activePreset.ratio_height)) {
          payload.focal_x = Number(focalX.toFixed(4));
          payload.focal_y = Number(focalY.toFixed(4));
        } else {
          payload.box = { ...finalBox, unit: "px" };
        }
      } else if (mode === "ratio" && customRatio) {
        payload.ratio = `${customRatio.w}:${customRatio.h}`;
        if (isMaxRatioBox(box, sourceW, sourceH, customRatio.w, customRatio.h)) {
          payload.focal_x = Number(focalX.toFixed(4));
          payload.focal_y = Number(focalY.toFixed(4));
        } else {
          payload.box = { ...finalBox, unit: "px" };
        }
      } else {
        payload.box = { ...finalBox, unit: "px" };
      }

      if (outputFormat !== "original") payload.output_format = outputFormat;
      const trimmedTitle = title.trim();
      if (trimmedTitle) payload.title = trimmedTitle;
      if (tagsInput !== initialTags) payload.tags = parseTags(tagsInput);

      const result = await api<MaterialCropOut>(`/materials/${encodeURIComponent(material.id)}/crop`, {
        method: "POST",
        body: payload as Record<string, unknown>,
      });
      await client.invalidateQueries({ queryKey: keys.materialsAll });
      notify(t(result.deduplicated ? "materials.crop.deduplicated" : "materials.crop.created"), result.deduplicated ? "info" : "success");
      onCropped(result.material, result.deduplicated);
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const leftPct = hasImageSize ? (box.x / sourceW) * 100 : 0;
  const topPct = hasImageSize ? (box.y / sourceH) * 100 : 0;
  const widthPct = hasImageSize ? (box.width / sourceW) * 100 : 100;
  const heightPct = hasImageSize ? (box.height / sourceH) * 100 : 100;
  const rightPct = Math.max(0, 100 - leftPct - widthPct);
  const bottomPct = Math.max(0, 100 - topPct - heightPct);

  const outputRatioLabel = activeRatio
    ? `${activeRatio.w}:${activeRatio.h}`
    : aspectLabel(safeBox.width, safeBox.height);

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("materials.crop.modalTitle")}
      description={t("materials.crop.modalDescription")}
      size="xl"
    >
      <form className="flex flex-col gap-5" onSubmit={submit} noValidate>
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
          {/* Preview stage */}
          <div className="flex min-w-0 flex-col gap-3">
            <div
              aria-label={t("materials.crop.canvasLabel")}
              className="flex min-h-[260px] items-center justify-center overflow-hidden rounded-2xl border border-separator-border bg-background-tertiary-default p-3"
            >
              <div
                ref={stageRef}
                dir="ltr"
                onPointerDown={onBackdropPointerDown}
                className="relative inline-block max-w-full cursor-crosshair select-none leading-none"
              >
                <img
                  src={materialFileUrl(material.id)}
                  alt={material.title || t("materials.untitled")}
                  draggable={false}
                  onLoad={(event) => {
                    const img = event.currentTarget;
                    setImageError(false);
                    if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                      setNaturalSize({ w: img.naturalWidth, h: img.naturalHeight });
                    }
                  }}
                  onError={() => setImageError(true)}
                  className="block max-h-[380px] w-auto max-w-full select-none"
                />
                {hasImageSize && (
                  <div className="pointer-events-none absolute inset-0">
                    {/* Scrim outside the active crop rectangle */}
                    <div className="absolute inset-x-0 top-0 bg-black/55" style={{ height: `${topPct}%` }} />
                    <div className="absolute inset-x-0 bottom-0 bg-black/55" style={{ height: `${bottomPct}%` }} />
                    <div
                      className="absolute left-0 bg-black/55"
                      style={{ top: `${topPct}%`, height: `${heightPct}%`, width: `${leftPct}%` }}
                    />
                    <div
                      className="absolute right-0 bg-black/55"
                      style={{ top: `${topPct}%`, height: `${heightPct}%`, width: `${rightPct}%` }}
                    />

                    {/* Interactive crop rectangle */}
                    <div
                      role="application"
                      tabIndex={0}
                      aria-label={t("materials.crop.cropBoxLabel")}
                      onKeyDown={onBoxKeyDown}
                      onPointerDown={(e) => startDrag("move", e)}
                      onPointerMove={onDragMove}
                      onPointerUp={endDrag}
                      onPointerCancel={endDrag}
                      style={{
                        left: `${leftPct}%`,
                        top: `${topPct}%`,
                        width: `${widthPct}%`,
                        height: `${heightPct}%`,
                      }}
                      className={cx(
                        "pointer-events-auto absolute cursor-move touch-none border-2 border-control-indicator-background shadow-sm outline-none",
                        "ring-1 ring-accent-500 focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                      )}
                    >
                      {/* Rule-of-thirds grid */}
                      <span
                        aria-hidden
                        className="pointer-events-none absolute inset-y-0 left-1/3 w-px bg-control-indicator-background/45"
                      />
                      <span
                        aria-hidden
                        className="pointer-events-none absolute inset-y-0 left-2/3 w-px bg-control-indicator-background/45"
                      />
                      <span
                        aria-hidden
                        className="pointer-events-none absolute inset-x-0 top-1/3 h-px bg-control-indicator-background/45"
                      />
                      <span
                        aria-hidden
                        className="pointer-events-none absolute inset-x-0 top-2/3 h-px bg-control-indicator-background/45"
                      />
                      {/* Center focal reticle */}
                      <span
                        aria-hidden
                        className="pointer-events-none absolute top-1/2 left-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-control-indicator-background bg-accent-500 shadow-xs"
                      />
                      {/* Four corner resize handles */}
                      {CORNERS.map((corner) => (
                        <button
                          key={corner.id}
                          type="button"
                          tabIndex={-1}
                          aria-label={t("materials.crop.resizeHandle")}
                          onPointerDown={(e) => startDrag(corner.id, e)}
                          onPointerMove={onDragMove}
                          onPointerUp={endDrag}
                          onPointerCancel={endDrag}
                          className={cx(
                            "absolute z-10 size-3.5 touch-none rounded-full border-2 border-accent-500 bg-control-indicator-background shadow-xs",
                            corner.pos,
                            corner.cursor,
                          )}
                        />
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>

            {/* Live dimensions & framing quick controls */}
            {hasImageSize && (
              <div className="flex flex-col gap-2 rounded-xl bg-background-secondary-default px-3.5 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-medium text-text-primary tabular-nums">
                    <span>
                      {t("materials.crop.outputSize", {
                        width: safeBox.width,
                        height: safeBox.height,
                        ratio: outputRatioLabel,
                      })}
                    </span>
                    <span className="text-caption-1-regular text-text-tertiary">
                      {t("materials.crop.sourceSize", { width: sourceW, height: sourceH })}
                    </span>
                  </div>
                  <div className="flex items-center gap-1">
                    <Button variant="ghost" size="xs" leadingIcon={RiFocus3Line} onClick={centerCurrentBox}>
                      {t("materials.crop.center")}
                    </Button>
                    <Button variant="ghost" size="xs" leadingIcon={RiRestartLine} onClick={resetBox}>
                      {t("materials.crop.reset")}
                    </Button>
                  </div>
                </div>
                <p className="text-caption-1-regular text-text-tertiary tabular-nums">
                  {t("materials.crop.regionSize", {
                    width: safeBox.width,
                    height: safeBox.height,
                    x: safeBox.x,
                    y: safeBox.y,
                  })}
                </p>
              </div>
            )}

            {/* Focal sliders when the crop frame can pan along X or Y */}
            {hasImageSize && (canMoveX || canMoveY) && (
              <div className="flex flex-col gap-2 rounded-xl border border-separator-border px-3.5 py-3">
                <p className="text-caption-1-regular text-text-tertiary">{t("materials.crop.focalHint")}</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  {canMoveX && (
                    <Slider
                      label={t("materials.crop.focalX")}
                      thumbLabel={t("materials.crop.focalX")}
                      showTooltip={false}
                      minValue={0}
                      maxValue={100}
                      value={panXPercent}
                      onChange={(val) => setPanPercent("x", val)}
                    />
                  )}
                  {canMoveY && (
                    <Slider
                      label={t("materials.crop.focalY")}
                      thumbLabel={t("materials.crop.focalY")}
                      showTooltip={false}
                      minValue={0}
                      maxValue={100}
                      value={panYPercent}
                      onChange={(val) => setPanPercent("y", val)}
                    />
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Controls column */}
          <div className="flex min-w-0 flex-col gap-4">
            <SegmentedControl
              aria-label={t("materials.crop.modeLabel")}
              selectedKeys={[mode]}
              onSelectionChange={(selection) => {
                const [next] = [...selection];
                if (next === "preset" || next === "ratio" || next === "free") {
                  setMode(next);
                  setError(null);
                }
              }}
              className="w-full"
            >
              <SegmentedControlItem id="preset" className="flex-1">
                {t("materials.crop.modes.preset")}
              </SegmentedControlItem>
              <SegmentedControlItem id="ratio" className="flex-1">
                {t("materials.crop.modes.ratio")}
              </SegmentedControlItem>
              <SegmentedControlItem id="free" className="flex-1">
                {t("materials.crop.modes.free")}
              </SegmentedControlItem>
            </SegmentedControl>

            {mode === "preset" && (
              <div className="flex flex-col gap-3">
                {presetsQuery.isPending ? (
                  <Skeleton className="h-[180px]" />
                ) : presetsQuery.isError ? (
                  <ErrorState error={presetsQuery.error} onRetry={() => void presetsQuery.refetch()} />
                ) : groups.length === 0 ? (
                  <p className="rounded-xl bg-background-secondary-default px-3.5 py-3 text-body-2-regular text-text-secondary">
                    {t("materials.crop.presetsEmpty")}
                  </p>
                ) : (
                  <div
                    role="radiogroup"
                    aria-label={t("materials.crop.presetsLabel")}
                    className="flex max-h-[260px] flex-col gap-3 overflow-y-auto pe-1"
                  >
                    {groups.map((group) => (
                      <div key={group.platformCode} className="flex flex-col gap-1.5">
                        <div className="flex items-center gap-2">
                          <PlatformMark code={group.platformCode} platform={group.platform} size="sm" />
                          <span className="text-caption-1-medium text-text-secondary">
                            {platformName(group.platform, group.platformCode, locale)}
                          </span>
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          {group.presets.map((preset) => {
                            const selected = activePreset?.code === preset.code;
                            return (
                              <button
                                key={preset.code}
                                type="button"
                                role="radio"
                                aria-checked={selected}
                                onClick={() => setSelectedPresetCode(preset.code)}
                                className={cx(
                                  "flex flex-col items-start gap-1 rounded-xl border px-3 py-2 text-start outline-none transition-colors",
                                  "focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                                  selected
                                    ? "border-accent-500 bg-pill-tab-blue-selected-background"
                                    : "border-border-button-default bg-background-primary-default hover:border-border-button-hover dark:bg-background-tertiary-default",
                                )}
                              >
                                <span className="flex w-full items-center justify-between gap-1.5">
                                  <span className="text-body-semibold text-text-primary tabular-nums">{preset.ratio}</span>
                                  <Chip variant="caption" color={preset.role === "cover" ? "blue" : "soft"}>
                                    {t(`materials.crop.role.${preset.role}`)}
                                  </Chip>
                                </span>
                                <span className="line-clamp-1 text-caption-1-regular text-text-secondary">
                                  {shortPresetLabel(preset, group.platform, locale)}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {mode === "ratio" && (
              <div className="flex flex-col gap-3 rounded-xl border border-separator-border p-3.5">
                <div className="flex flex-col gap-1.5">
                  <span className="text-caption-1-medium text-text-tertiary">{t("materials.crop.customRatioQuick")}</span>
                  <PillTabList aria-label={t("materials.crop.customRatioQuick")} className="flex-wrap">
                    {QUICK_CUSTOM_RATIOS.map((item) => {
                      const key = `${item.w}:${item.h}`;
                      const selected = customRatio?.w === item.w && customRatio?.h === item.h;
                      return (
                        <PillTab
                          key={key}
                          variant="gray"
                          isSelected={selected}
                          onSelect={() => {
                            setCustomW(String(item.w));
                            setCustomH(String(item.h));
                          }}
                        >
                          <span className="tabular-nums">{key}</span>
                        </PillTab>
                      );
                    })}
                  </PillTabList>
                </div>
                <div className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-end gap-2">
                  <Input
                    label={t("materials.crop.customRatioWidth")}
                    inputMode="numeric"
                    value={customW}
                    onChange={setCustomW}
                    isInvalid={customRatio === null}
                    size="small"
                  />
                  <span className="pb-2 text-body-semibold text-text-tertiary" aria-hidden>
                    :
                  </span>
                  <Input
                    label={t("materials.crop.customRatioHeight")}
                    inputMode="numeric"
                    value={customH}
                    onChange={setCustomH}
                    isInvalid={customRatio === null}
                    size="small"
                  />
                </div>
                {customRatio === null && (
                  <p className="text-caption-1-regular text-text-error-primary">{t("materials.crop.customRatioInvalid")}</p>
                )}
              </div>
            )}

            {mode === "free" && (
              <p className="rounded-xl bg-background-secondary-default px-3.5 py-2.5 text-body-2-regular text-text-secondary">
                {t("materials.crop.freeHint")}
              </p>
            )}

            {/* Output metadata options */}
            <div className="flex flex-col gap-3 border-t border-separator-border pt-3">
              <span className="text-caption-1-medium text-text-tertiary">{t("materials.crop.optionsTitle")}</span>
              <Input
                label={t("materials.crop.titleLabel")}
                hint={t("materials.crop.titleHint")}
                placeholder={defaultTitlePreview}
                value={title}
                onChange={setTitle}
                maxLength={200}
                size="small"
              />
              <Input
                label={t("materials.crop.tagsLabel")}
                hint={t("materials.tagsHint")}
                placeholder={t("materials.tagsPlaceholder")}
                value={tagsInput}
                onChange={setTagsInput}
                size="small"
              />
              <SelectField
                label={t("materials.crop.formatLabel")}
                size="sm"
                value={outputFormat}
                onChange={(val) => setOutputFormat(val as OutputFormatChoice)}
                options={[
                  { id: "original", label: t("materials.crop.formatOriginal") },
                  { id: "jpeg", label: t("materials.crop.formatJpeg") },
                  { id: "png", label: t("materials.crop.formatPng") },
                  { id: "webp", label: t("materials.crop.formatWebp") },
                ]}
              />
            </div>

            <FormError message={error ?? (imageError ? t("errors.INVALID_IMAGE") : null)} />
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-separator-border pt-4">
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" leadingIcon={RiCropLine} disabled={!canSubmit}>
            {busy ? t("materials.crop.submitting") : t("materials.crop.submit")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
