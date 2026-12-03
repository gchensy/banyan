import type { MessageKey } from "@/lib/i18n/messages";
import type { Locale } from "@/lib/i18n/messages";
import type { Snapshot } from "@/lib/queries";

/** A count, or a dash when the platform did not show it: missing is never zero (docs/06 §8). */
export function formatCount(value: number | null | undefined, locale: Locale): string {
  return value == null ? "—" : value.toLocaleString(locale);
}

/** Rates as a percentage with one decimal (docs/10 §6). */
export function formatRate(value: number | null | undefined): string {
  return value == null ? "—" : `${(value * 100).toFixed(1)}%`;
}

export const WINDOW_LABEL: Record<Snapshot["window_kind"], MessageKey> = {
  d1: "metrics.window.d1",
  d7: "metrics.window.d7",
  d30: "metrics.window.d30",
  custom: "metrics.window.custom",
};

export const SOURCE_LABEL: Record<Snapshot["source"], MessageKey> = {
  api: "metrics.source.api",
  mcp: "metrics.source.mcp",
  import: "metrics.source.import",
  manual: "metrics.source.manual",
};

export const METRIC_FIELDS = ["views", "likes", "comments", "shares", "saves"] as const;
export type MetricField = (typeof METRIC_FIELDS)[number];
