"use client";

import { useId, useMemo, useState } from "react";

import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { formatDay } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  type AccountAnalyticsItem,
  type AccountGrowthPoint,
  type MetricSource,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { Panel } from "../page";
import { formatCount, GROWTH_CHART_METRICS, SOURCE_LABEL, type AccountMetricField } from "./numbers";

/** Semantic color tokens from `styles/viz.css` and `styles/theme.css` (zero raw hex colors). */
const SERIES_COLORS = [
  "var(--viz-1)",
  "var(--viz-2)",
  "var(--viz-3)",
  "var(--color-status-purple-text)",
  "var(--color-status-cyan-text)",
  "var(--color-status-rose-text)",
] as const;

const SERIES_DASHES = ["", "", "", "6 3", "2 3", "8 3 2 3"] as const;

const VIEW_W = 860;
const VIEW_H = 290;
const PAD = { top: 18, right: 20, bottom: 34, left: 60 };
const PLOT_W = VIEW_W - PAD.left - PAD.right;
const PLOT_H = VIEW_H - PAD.top - PAD.bottom;

function dayToMs(day: string): number {
  const [y, m, d] = day.split("-").map(Number);
  return Date.UTC(y, m - 1, d);
}

interface SeriesPoint {
  day: string;
  ms: number;
  x: number;
  y: number;
  value: number;
  source: MetricSource;
}

interface PreparedSeries {
  id: string;
  label: string;
  color: string;
  dash: string;
  /** Contiguous non-null segments; null readings break the path so gaps are never connected as 0. */
  segments: SeriesPoint[][];
  byDay: Map<string, { value: number | null; source: MetricSource }>;
  pointCount: number;
}

function niceScale(minVal: number, maxVal: number): { min: number; max: number; ticks: number[] } {
  if (minVal === maxVal) {
    if (maxVal === 0) return { min: 0, max: 4, ticks: [0, 1, 2, 3, 4] };
    const pad = Math.max(1, Math.ceil(Math.abs(maxVal) * 0.1));
    const low = Math.max(0, minVal - pad);
    const high = maxVal + pad;
    const step = (high - low) / 4;
    const ticks = [...new Set([0, 1, 2, 3, 4].map((i) => Math.round(low + step * i)))];
    return {
      min: low,
      max: high,
      ticks,
    };
  }
  const span = maxVal - minVal;
  const rawStep = span / 4;
  const mag = 10 ** Math.floor(Math.log10(rawStep));
  const norm = rawStep / mag;
  const niceNorm = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  const step = niceNorm * mag;
  const min = Math.max(0, Math.floor(minVal / step) * step);
  const max = Math.ceil(maxVal / step) * step;
  const ticks: number[] = [];
  for (let v = min; v <= max + step * 0.001; v += step) {
    const rounded = Math.round(v);
    if (ticks[ticks.length - 1] !== rounded) ticks.push(rounded);
  }
  return { min, max: Math.max(max, min + step), ticks };
}

function formatCompactTick(value: number, locale: string): string {
  if (Math.abs(value) >= 10_000) {
    return new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(value);
  }
  return value.toLocaleString(locale);
}

/**
 * Responsive semantic-token SVG line/area chart overlaying account metrics over time (docs/04 §6, docs/10 §6).
 *
 * Rules enforced:
 * - Single Y axis (never dual Y axes).
 * - Missing / null values break the path instead of plotting or connecting through 0.
 * - Includes an accessible Chart / Table view switch.
 */
export function GrowthCurveChart({
  items,
  platforms,
  defaultMetric = "followers",
  className,
}: {
  items: readonly AccountAnalyticsItem[];
  platforms: readonly Platform[];
  defaultMetric?: AccountMetricField;
  className?: string;
}) {
  const { t, locale } = useI18n();
  const gradientPrefix = useId();
  const [metric, setMetric] = useState<AccountMetricField>(defaultMetric);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [hiddenIds, setHiddenIds] = useState<ReadonlySet<string>>(() => new Set());
  const [activeDay, setActiveDay] = useState<string | null>(null);

  const effectiveHiddenIds = useMemo(() => {
    const present = new Set(items.map((item) => item.card.account_id));
    const filtered = new Set<string>();
    for (const id of hiddenIds) {
      if (present.has(id)) filtered.add(id);
    }
    // Never hide every visible series at once after upstream filters narrow `items`.
    return filtered.size >= items.length ? new Set<string>() : filtered;
  }, [items, hiddenIds]);

  const visibleItems = useMemo(
    () => items.filter((item) => !effectiveHiddenIds.has(item.card.account_id)),
    [items, effectiveHiddenIds],
  );

  const chart = useMemo(() => {
    const allDaysSet = new Set<string>();
    let minVal = Infinity;
    let maxVal = -Infinity;
    let totalPoints = 0;

    for (const item of visibleItems) {
      for (const point of item.series) {
        allDaysSet.add(point.captured_on);
        const v = point[metric];
        if (v != null) {
          totalPoints += 1;
          if (v < minVal) minVal = v;
          if (v > maxVal) maxVal = v;
        }
      }
    }

    const allDays = [...allDaysSet].sort();
    const minMs = allDays.length > 0 ? dayToMs(allDays[0]) : 0;
    const maxMs = allDays.length > 0 ? dayToMs(allDays[allDays.length - 1]) : 0;
    const spanMs = Math.max(0, maxMs - minMs);

    const xFor = (day: string) => {
      if (allDays.length <= 1 || spanMs === 0) return PAD.left + PLOT_W / 2;
      return PAD.left + ((dayToMs(day) - minMs) / spanMs) * PLOT_W;
    };

    const yScale = totalPoints > 0 ? niceScale(minVal, maxVal) : { min: 0, max: 1, ticks: [0, 1] };
    const ySpan = Math.max(1, yScale.max - yScale.min);
    const yFor = (value: number) => PAD.top + PLOT_H - ((value - yScale.min) / ySpan) * PLOT_H;

    const prepared: PreparedSeries[] = visibleItems.map((item, idx) => {
      const originalIdx = items.findIndex((other) => other.card.account_id === item.card.account_id);
      const colorIdx = originalIdx >= 0 ? originalIdx : idx;
      const platform = platforms.find((p) => p.code === item.card.platform_code);
      const label =
        items.length > 1
          ? `${item.card.display_name} (${platformName(platform, item.card.platform_code, locale)})`
          : item.card.display_name;

      const byDay = new Map<string, { value: number | null; source: MetricSource }>();
      const segments: SeriesPoint[][] = [];
      let current: SeriesPoint[] = [];
      let pointCount = 0;

      // Sort defensively by date ascending; explicit null values split segments cleanly (never 0).
      const sortedSeries: AccountGrowthPoint[] = [...item.series].sort((a, b) =>
        a.captured_on.localeCompare(b.captured_on),
      );
      for (const point of sortedSeries) {
        const val = point[metric];
        byDay.set(point.captured_on, { value: val, source: point.source });
        if (val == null) {
          if (current.length > 0) {
            segments.push(current);
            current = [];
          }
          continue;
        }
        pointCount += 1;
        current.push({
          day: point.captured_on,
          ms: dayToMs(point.captured_on),
          x: xFor(point.captured_on),
          y: yFor(val),
          value: val,
          source: point.source,
        });
      }
      if (current.length > 0) segments.push(current);

      return {
        id: item.card.account_id,
        label,
        color: SERIES_COLORS[colorIdx % SERIES_COLORS.length],
        dash: SERIES_DASHES[colorIdx % SERIES_DASHES.length],
        segments,
        byDay,
        pointCount,
      };
    });

    // Pick up to 6 evenly spaced X-axis tick labels.
    const xTicks: { day: string; x: number }[] = [];
    if (allDays.length === 1) {
      xTicks.push({ day: allDays[0], x: xFor(allDays[0]) });
    } else if (allDays.length > 1) {
      const maxTicks = Math.min(6, allDays.length);
      for (let i = 0; i < maxTicks; i++) {
        const index = Math.round((i * (allDays.length - 1)) / (maxTicks - 1));
        const day = allDays[index];
        if (!xTicks.some((tick) => tick.day === day)) {
          xTicks.push({ day, x: xFor(day) });
        }
      }
    }

    return {
      allDays,
      xFor,
      yFor,
      yScale,
      xTicks,
      prepared,
      totalPoints,
    };
  }, [visibleItems, items, metric, platforms, locale]);

  const effectiveActiveDay =
    activeDay && chart.allDays.includes(activeDay) ? activeDay : null;

  function toggleSeries(accountId: string) {
    const next = new Set(effectiveHiddenIds);
    if (next.has(accountId)) {
      next.delete(accountId);
    } else if (next.size + 1 < items.length) {
      next.add(accountId);
    }
    setHiddenIds(next);
  }

  const metricLabel = t(`accountAnalytics.curve.metric.${metric}`);
  const showArea = chart.prepared.length === 1;

  return (
    <Panel
      className={className}
      title={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>{t("accountAnalytics.curve.title")}</span>
          <SegmentedControl
            aria-label={t("accountAnalytics.curve.viewAria")}
            selectedKeys={[view]}
            onSelectionChange={(keys) => {
              const [selected] = [...keys];
              if (selected === "chart" || selected === "table") setView(selected);
            }}
          >
            <SegmentedControlItem id="chart">{t("accountAnalytics.curve.chartView")}</SegmentedControlItem>
            <SegmentedControlItem id="table">{t("accountAnalytics.curve.tableView")}</SegmentedControlItem>
          </SegmentedControl>
        </div>
      }
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SegmentedControl
          aria-label={t("accountAnalytics.curve.metricAria")}
          selectedKeys={[metric]}
          onSelectionChange={(keys) => {
            const [selected] = [...keys];
            if (selected) setMetric(selected as AccountMetricField);
          }}
        >
          {GROWTH_CHART_METRICS.map((field) => (
            <SegmentedControlItem key={field} id={field}>
              {t(`accountAnalytics.curve.metric.${field}`)}
            </SegmentedControlItem>
          ))}
        </SegmentedControl>

        {items.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {items.map((item, idx) => {
              const hidden = effectiveHiddenIds.has(item.card.account_id);
              const color = SERIES_COLORS[idx % SERIES_COLORS.length];
              return (
                <button
                  key={item.card.account_id}
                  type="button"
                  aria-pressed={!hidden}
                  onClick={() => toggleSeries(item.card.account_id)}
                  className={cx(
                    "inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-caption-1-medium transition-opacity outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                    hidden
                      ? "border-separator-border bg-background-primary-default text-text-tertiary opacity-50"
                      : "border-border-button-default bg-background-primary-default text-text-primary",
                  )}
                >
                  <span
                    className="size-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: color }}
                    aria-hidden
                  />
                  <span className="max-w-[160px] truncate">{item.card.display_name}</span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {chart.totalPoints === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-8 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("accountAnalytics.curve.empty")}
        </p>
      ) : view === "chart" ? (
        <div className="flex flex-col gap-2">
          <div className="relative rounded-xl bg-background-primary-default p-3 dark:bg-background-tertiary-default">
            <svg
              role="img"
              aria-label={t("accountAnalytics.curve.chartAria", { metric: metricLabel })}
              viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
              className="h-auto w-full select-none"
              onMouseLeave={() => setActiveDay(null)}
            >
              {showArea && chart.prepared[0] && (
                <defs>
                  <linearGradient id={`${gradientPrefix}-area`} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={chart.prepared[0].color} stopOpacity="0.22" />
                    <stop offset="100%" stopColor={chart.prepared[0].color} stopOpacity="0.02" />
                  </linearGradient>
                </defs>
              )}

              {/* Horizontal grid lines & Y-axis ticks */}
              {chart.yScale.ticks.map((tick) => {
                const y = chart.yFor(tick);
                return (
                  <g key={tick}>
                    <line
                      x1={PAD.left}
                      y1={y}
                      x2={VIEW_W - PAD.right}
                      y2={y}
                      stroke="var(--viz-grid)"
                      strokeWidth={1}
                    />
                    <text
                      x={PAD.left - 8}
                      y={y + 4}
                      textAnchor="end"
                      fill="var(--viz-tick)"
                      fontSize={11}
                      className="tabular-nums"
                    >
                      {formatCompactTick(tick, locale)}
                    </text>
                  </g>
                );
              })}

              {/* X-axis baseline & ticks */}
              <line
                x1={PAD.left}
                y1={PAD.top + PLOT_H}
                x2={VIEW_W - PAD.right}
                y2={PAD.top + PLOT_H}
                stroke="var(--viz-axis)"
                strokeWidth={1}
              />
              {chart.xTicks.map((tick) => (
                <text
                  key={tick.day}
                  x={tick.x}
                  y={VIEW_H - 10}
                  textAnchor="middle"
                  fill="var(--viz-tick)"
                  fontSize={11}
                >
                  {formatDay(tick.day, locale, false)}
                </text>
              ))}

              {/* Active hover vertical guideline */}
              {effectiveActiveDay && (
                <line
                  x1={chart.xFor(effectiveActiveDay)}
                  y1={PAD.top}
                  x2={chart.xFor(effectiveActiveDay)}
                  y2={PAD.top + PLOT_H}
                  stroke="var(--viz-axis)"
                  strokeWidth={1}
                  strokeDasharray="3 3"
                />
              )}

              {/* Data series paths & dots (broken across null gaps) */}
              {chart.prepared.map((series) => (
                <g key={series.id}>
                  {series.segments.map((segment, segIdx) => {
                    const linePath = segment
                      .map((pt, i) => `${i === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
                      .join(" ");
                    const baseY = PAD.top + PLOT_H;
                    const areaPath =
                      showArea && segment.length >= 2
                        ? `${linePath} L ${segment[segment.length - 1].x.toFixed(1)} ${baseY} L ${segment[0].x.toFixed(1)} ${baseY} Z`
                        : null;
                    return (
                      <g key={`${series.id}-${segIdx}`}>
                        {areaPath && (
                          <path d={areaPath} fill={`url(#${gradientPrefix}-area)`} />
                        )}
                        {segment.length >= 2 && (
                          <path
                            d={linePath}
                            fill="none"
                            stroke={series.color}
                            strokeWidth={2.25}
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeDasharray={series.dash || undefined}
                          />
                        )}
                        {segment.map((pt) => {
                          const isActive = effectiveActiveDay === pt.day;
                          const showDot = isActive || segment.length === 1 || chart.allDays.length <= 24;
                          if (!showDot) return null;
                          return (
                            <circle
                              key={pt.day}
                              cx={pt.x}
                              cy={pt.y}
                              r={isActive ? 4.5 : 3}
                              fill={series.color}
                              stroke="var(--color-background-primary-default)"
                              strokeWidth={1.5}
                            />
                          );
                        })}
                      </g>
                    );
                  })}
                </g>
              ))}

              {/* Interactive vertical hover hit strips per date */}
              {chart.allDays.map((day, idx) => {
                const x = chart.xFor(day);
                const prevX = idx > 0 ? chart.xFor(chart.allDays[idx - 1]) : PAD.left;
                const nextX = idx < chart.allDays.length - 1 ? chart.xFor(chart.allDays[idx + 1]) : VIEW_W - PAD.right;
                const left = idx === 0 ? PAD.left : (prevX + x) / 2;
                const right = idx === chart.allDays.length - 1 ? VIEW_W - PAD.right : (x + nextX) / 2;
                return (
                  <rect
                    key={day}
                    x={left}
                    y={PAD.top}
                    width={Math.max(4, right - left)}
                    height={PLOT_H}
                    fill="transparent"
                    onMouseEnter={() => setActiveDay(day)}
                    onFocus={() => setActiveDay(day)}
                    tabIndex={0}
                    aria-label={formatDay(day, locale)}
                    className="outline-none"
                  />
                );
              })}
            </svg>

            {/* Hover readout strip */}
            {effectiveActiveDay && (
              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-separator-border pt-2 text-caption-1-regular">
                <span className="font-medium text-text-primary">{formatDay(effectiveActiveDay, locale)}</span>
                {chart.prepared.map((series) => {
                  const reading = series.byDay.get(effectiveActiveDay);
                  return (
                    <span key={series.id} className="inline-flex items-center gap-1.5 text-text-secondary">
                      <span
                        className="size-2 shrink-0 rounded-full"
                        style={{ backgroundColor: series.color }}
                        aria-hidden
                      />
                      <span>{series.label}</span>
                      <span className="font-medium text-text-primary tabular-nums">
                        {formatCount(reading?.value, locale)}
                      </span>
                      {reading && (
                        <span className="text-text-tertiary">({t(SOURCE_LABEL[reading.source])})</span>
                      )}
                    </span>
                  );
                })}
              </div>
            )}
          </div>

          {chart.totalPoints === 1 && (
            <p className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.curve.singlePointHint")}</p>
          )}
          <p className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.curve.gapNote")}</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 dark:bg-background-tertiary-default">
          <table className="w-full min-w-[480px] text-body-2-regular">
            <thead>
              <tr className="text-caption-1-medium text-text-tertiary">
                <th className="py-1.5 pe-3 text-start font-medium">{t("accountAnalytics.curve.dateColumn")}</th>
                {chart.prepared.map((series) => (
                  <th key={series.id} className="px-2 py-1.5 text-end font-medium">
                    {series.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...chart.allDays].reverse().map((day) => (
                <tr key={day} className="border-t border-separator-border text-text-primary">
                  <td className="py-1.5 pe-3 whitespace-nowrap font-medium">{formatDay(day, locale)}</td>
                  {chart.prepared.map((series) => {
                    const reading = series.byDay.get(day);
                    return (
                      <td key={series.id} className="px-2 py-1.5 text-end tabular-nums">
                        {formatCount(reading?.value, locale)}
                        {reading && reading.value != null && (
                          <span className="ms-1.5 text-caption-1-regular text-text-tertiary">
                            {t(SOURCE_LABEL[reading.source])}
                          </span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
