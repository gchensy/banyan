"use client";

import { RiBilibiliLine, RiBookOpenLine, RiTwitterXLine, RiZhihuLine } from "@remixicon/react";
import type { ComponentType } from "react";

import type { Platform } from "@/lib/queries";
import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;

/**
 * Glyphs for the platforms Remix Icon draws, plus a book for Xiaohongshu (小红书, "little red book"),
 * which it doesn't. Names come from the registry (`GET /platforms`); a platform added there without
 * a glyph here still gets a mark, the first letter of its name, so the UI never has to change to show
 * a new platform.
 */
const GLYPHS: Record<string, IconComponent> = {
  xiaohongshu: RiBookOpenLine,
  x: RiTwitterXLine,
  bilibili: RiBilibiliLine,
  zhihu: RiZhihuLine,
};

export function PlatformMark({
  code,
  platform,
  size = "md",
  className,
}: {
  code: string;
  platform?: Platform;
  size?: "sm" | "md";
  className?: string;
}) {
  const { locale } = useI18n();
  const Glyph = GLYPHS[code];
  const name = platform ? (locale === "zh-CN" ? platform.name_zh : platform.name_en) : code;
  return (
    <span
      aria-hidden
      className={cx(
        "inline-flex shrink-0 items-center justify-center rounded-lg border border-border-button-default bg-background-primary-default text-text-primary",
        size === "sm" ? "size-6 rounded-md text-caption-1-semibold" : "size-8 text-headline-semibold",
        className,
      )}
    >
      {Glyph ? <Glyph className={size === "sm" ? "size-3.5" : "size-[18px]"} aria-hidden /> : Array.from(name)[0]?.toUpperCase()}
    </span>
  );
}
