import type { MessageKey } from "@/lib/i18n/messages";
import type { Locale } from "@/lib/i18n/messages";
import type { Snapshot } from "@/lib/queries";

/** A count, or a dash when the platform did not show it: missing is never zero (docs/06 §8). */
export function formatCount(value: number | null | undefined, locale: Locale): string {
  return value == null ? "—" : value.toLocaleString(locale);
}

/** A signed delta (`+120`, `-15`, `0`), or a dash when missing (never zero). */
export function formatSignedCount(value: number | null | undefined, locale: Locale): string {
  if (value == null) return "—";
  if (value > 0) return `+${value.toLocaleString(locale)}`;
  return value.toLocaleString(locale);
}

/** Rates as a percentage with one decimal (docs/10 §6). */
export function formatRate(value: number | null | undefined): string {
  return value == null ? "—" : `${(value * 100).toFixed(1)}%`;
}

/** A signed growth rate (`+12.4%`, `-3.1%`, `0.0%`), or a dash when missing. */
export function formatSignedRate(value: number | null | undefined): string {
  if (value == null) return "—";
  const pct = (value * 100).toFixed(1);
  return value > 0 ? `+${pct}%` : `${pct}%`;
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

export const ACCOUNT_METRIC_FIELDS = [
  "followers",
  "following",
  "posts_count",
  "likes_total",
  "reads_total",
  "collects_total",
] as const;
export type AccountMetricField = (typeof ACCOUNT_METRIC_FIELDS)[number];

/** Primary growth curve metrics featured for account trend overlay (docs/04 §6). */
export const GROWTH_CHART_METRICS = [
  "followers",
  "likes_total",
  "reads_total",
  "collects_total",
  "posts_count",
  "following",
] as const satisfies readonly AccountMetricField[];
