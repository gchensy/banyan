"use client";

import {
  RiAlertLine,
  RiArrowDownLine,
  RiArrowUpLine,
  RiErrorWarningLine,
  RiExternalLinkLine,
  RiTimeLine,
} from "@remixicon/react";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { formatDate, formatDay } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  type ErAnomalyItem,
  type Platform,
  type TimeDimensionOut,
  type TimeGranularity,
  type TimeTrendBucket,
  type WeekdayHourCell,
  type WeekdayHourHeatmapOut,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AppLink } from "../link";
import { Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { HeatmapLegend, sequentialLevel, sequentialStyle } from "./history-dimensions";
import {
  formatCount,
  formatRate,
  formatSignedCount,
  formatSignedRate,
  SOURCE_LABEL,
  WINDOW_LABEL,
} from "./numbers";

const WEEKDAY_KEYS: readonly MessageKey[] = [
  "historyAnalytics.weekdays.mon",
  "historyAnalytics.weekdays.tue",
  "historyAnalytics.weekdays.wed",
  "historyAnalytics.weekdays.thu",
  "historyAnalytics.weekdays.fri",
  "historyAnalytics.weekdays.sat",
  "historyAnalytics.weekdays.sun",
];

const HOURS = Array.from({ length: 24 }, (_, i) => i);
const TREND_METRICS = ["median_er", "posts", "total_engagement"] as const;
type TrendMetric = (typeof TREND_METRICS)[number];

const TREND_W = 840;
const TREND_H = 240;
const TREND_PAD = { top: 18, right: 20, bottom: 32, left: 60 };
const TREND_PLOT_W = TREND_W - TREND_PAD.left - TREND_PAD.right;
const TREND_PLOT_H = TREND_H - TREND_PAD.top - TREND_PAD.bottom;

function formatHour(hour: number): string {
  return `${String(hour).padStart(2, "0")}:00`;
}

function niceAxis(maxVal: number, isRate: boolean): { max: number; ticks: number[] } {
  if (maxVal <= 0) {
    return isRate
      ? { max: 0.08, ticks: [0, 0.02, 0.04, 0.06, 0.08] }
      : { max: 4, ticks: [0, 1, 2, 3, 4] };
  }
  const scaled = isRate ? maxVal * 100 : maxVal;
  const rawStep = scaled / 4;
  const mag = 10 ** Math.floor(Math.log10(Math.max(rawStep, 0.01)));
  const norm = rawStep / mag;
  const niceNorm = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  const step = niceNorm * mag;
  const maxScaled = Math.max(step, Math.ceil(scaled / step) * step);
  const ticks: number[] = [];
  for (let v = 0; v <= maxScaled + step * 0.001; v += step) {
    ticks.push(isRate ? v / 100 : Math.round(v));
  }
  return { max: isRate ? maxScaled / 100 : maxScaled, ticks };
}

function formatTrendValue(value: number | null, metric: TrendMetric, locale: "zh-CN" | "en"): string {
  if (value == null) return "—";
  return metric === "median_er" ? formatRate(value) : value.toLocaleString(locale);
}

/** Single-Y-axis semantic-token trend SVG; breaks segments across null buckets so missing is never 0. */
function TimeTrendSection({
  trend,
  granularity,
  onGranularityChange,
}: {
  trend: readonly TimeTrendBucket[];
  granularity: TimeGranularity;
  onGranularityChange: (next: TimeGranularity) => void;
}) {
  const { t, locale } = useI18n();
  const [metric, setMetric] = useState<TrendMetric>("median_er");
  const [view, setView] = useState<"chart" | "table">("chart");
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const chart = useMemo(() => {
    const values = trend.map((b) => b[metric]);
    const present = values.filter((v): v is number => v != null);
    const maxVal = present.length > 0 ? Math.max(...present) : 0;
    const isRate = metric === "median_er";
    const scale = niceAxis(maxVal, isRate);

    const xFor = (idx: number) =>
      trend.length <= 1
        ? TREND_PAD.left + TREND_PLOT_W / 2
        : TREND_PAD.left + (idx / (trend.length - 1)) * TREND_PLOT_W;
    const yFor = (val: number) =>
      TREND_PAD.top + TREND_PLOT_H - (val / Math.max(scale.max, 0.0001)) * TREND_PLOT_H;

    const segments: { index: number; bucket: TimeTrendBucket; x: number; y: number; value: number }[][] = [];
    let current: { index: number; bucket: TimeTrendBucket; x: number; y: number; value: number }[] = [];
    trend.forEach((bucket, index) => {
      const val = bucket[metric];
      if (val == null) {
        if (current.length > 0) {
          segments.push(current);
          current = [];
        }
        return;
      }
      current.push({ index, bucket, x: xFor(index), y: yFor(val), value: val });
    });
    if (current.length > 0) segments.push(current);

    return { presentCount: present.length, scale, xFor, yFor, segments };
  }, [trend, metric]);

  const activeBucket = activeIndex != null ? trend[activeIndex] ?? null : null;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.byTime.trendTitle")}</h3>
          <SegmentedControl
            aria-label={t("historyAnalytics.byTime.granularityAria")}
            selectedKeys={[granularity]}
            onSelectionChange={(keys) => {
              const [next] = [...keys];
              if (next === "week" || next === "month") onGranularityChange(next);
            }}
          >
            <SegmentedControlItem id="week">{t("historyAnalytics.byTime.week")}</SegmentedControlItem>
            <SegmentedControlItem id="month">{t("historyAnalytics.byTime.month")}</SegmentedControlItem>
          </SegmentedControl>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl
            aria-label={t("accountAnalytics.curve.metricAria")}
            selectedKeys={[metric]}
            onSelectionChange={(keys) => {
              const [next] = [...keys];
              if (next) setMetric(next as TrendMetric);
            }}
          >
            {TREND_METRICS.map((m) => (
              <SegmentedControlItem key={m} id={m}>
                {t(`historyAnalytics.byTime.metric.${m}`)}
              </SegmentedControlItem>
            ))}
          </SegmentedControl>

          <SegmentedControl
            aria-label={t("accountAnalytics.curve.viewAria")}
            selectedKeys={[view]}
            onSelectionChange={(keys) => {
              const [next] = [...keys];
              if (next === "chart" || next === "table") setView(next);
            }}
          >
            <SegmentedControlItem id="chart">{t("accountAnalytics.curve.chartView")}</SegmentedControlItem>
            <SegmentedControlItem id="table">{t("accountAnalytics.curve.tableView")}</SegmentedControlItem>
          </SegmentedControl>
        </div>
      </div>

      {trend.length === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-6 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("historyAnalytics.byTime.trendEmpty")}
        </p>
      ) : (
        <div className="flex flex-col gap-3">
          {view === "chart" && (
            <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
              {chart.presentCount === 0 ? (
                <p className="py-6 text-center text-body-2-regular text-text-tertiary">
                  {t("accountAnalytics.curve.empty")}
                </p>
              ) : (
                <>
                  <svg
                    role="img"
                    aria-label={t("historyAnalytics.byTime.trendChartAria")}
                    viewBox={`0 0 ${TREND_W} ${TREND_H}`}
                    className="h-auto w-full select-none"
                    onMouseLeave={() => setActiveIndex(null)}
                  >
                    {chart.scale.ticks.map((tick, idx) => {
                      const y = chart.yFor(tick);
                      return (
                        <g key={idx}>
                          <line
                            x1={TREND_PAD.left}
                            y1={y}
                            x2={TREND_W - TREND_PAD.right}
                            y2={y}
                            stroke="var(--viz-grid)"
                            strokeWidth={1}
                          />
                          <text
                            x={TREND_PAD.left - 8}
                            y={y + 4}
                            textAnchor="end"
                            fill="var(--viz-tick)"
                            fontSize={11}
                            className="tabular-nums"
                          >
                            {formatTrendValue(tick, metric, locale)}
                          </text>
                        </g>
                      );
                    })}

                    <line
                      x1={TREND_PAD.left}
                      y1={TREND_PAD.top + TREND_PLOT_H}
                      x2={TREND_W - TREND_PAD.right}
                      y2={TREND_PAD.top + TREND_PLOT_H}
                      stroke="var(--viz-axis)"
                      strokeWidth={1}
                    />

                    {trend.map((bucket, idx) => {
                      const step = Math.max(1, Math.ceil(trend.length / 7));
                      const show = idx === 0 || idx === trend.length - 1 || idx % step === 0;
                      if (!show) return null;
                      return (
                        <text
                          key={bucket.period_start}
                          x={chart.xFor(idx)}
                          y={TREND_H - 10}
                          textAnchor={idx === 0 ? "start" : idx === trend.length - 1 ? "end" : "middle"}
                          fill="var(--viz-tick)"
                          fontSize={11}
                        >
                          {formatDay(bucket.period_start, locale, false)}
                        </text>
                      );
                    })}

                    {activeIndex != null && (
                      <line
                        x1={chart.xFor(activeIndex)}
                        y1={TREND_PAD.top}
                        x2={chart.xFor(activeIndex)}
                        y2={TREND_PAD.top + TREND_PLOT_H}
                        stroke="var(--viz-axis)"
                        strokeWidth={1}
                        strokeDasharray="3 3"
                      />
                    )}

                    {chart.segments.map((seg, segIdx) => {
                      const path = seg
                        .map((pt, i) => `${i === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
                        .join(" ");
                      return (
                        <g key={segIdx}>
                          {seg.length >= 2 && (
                            <path
                              d={path}
                              fill="none"
                              stroke="var(--viz-1)"
                              strokeWidth={2.25}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          )}
                          {seg.map((pt) => (
                            <circle
                              key={pt.bucket.period_start}
                              cx={pt.x}
                              cy={pt.y}
                              r={activeIndex === pt.index ? 4.5 : 3.2}
                              fill="var(--viz-1)"
                              stroke="var(--color-background-primary-default)"
                              strokeWidth={1.5}
                            />
                          ))}
                        </g>
                      );
                    })}

                    {trend.map((bucket, idx) => {
                      const x = chart.xFor(idx);
                      const prevX = idx > 0 ? chart.xFor(idx - 1) : TREND_PAD.left;
                      const nextX = idx < trend.length - 1 ? chart.xFor(idx + 1) : TREND_W - TREND_PAD.right;
                      const left = idx === 0 ? TREND_PAD.left : (prevX + x) / 2;
                      const right = idx === trend.length - 1 ? TREND_W - TREND_PAD.right : (x + nextX) / 2;
                      return (
                        <rect
                          key={bucket.period_start}
                          x={left}
                          y={TREND_PAD.top}
                          width={Math.max(8, right - left)}
                          height={TREND_PLOT_H}
                          fill="transparent"
                          tabIndex={0}
                          aria-label={`${formatDay(bucket.period_start, locale)}: ${formatTrendValue(bucket[metric], metric, locale)}`}
                          onMouseEnter={() => setActiveIndex(idx)}
                          onFocus={() => setActiveIndex(idx)}
                          className="outline-none"
                        />
                      );
                    })}
                  </svg>

                  {activeBucket && (
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-separator-border pt-2 text-caption-1-regular tabular-nums">
                      <span className="font-medium text-text-primary">
                        {formatDay(activeBucket.period_start, locale)} – {formatDay(activeBucket.period_end, locale)}
                      </span>
                      <span className="text-text-secondary">
                        {t("historyAnalytics.byTime.readoutPosts", {
                          posts: activeBucket.posts,
                          delta: formatSignedCount(activeBucket.posts_delta, locale),
                        })}
                      </span>
                      <span className="text-text-secondary">
                        {t("historyAnalytics.byTime.readoutEngagement", {
                          value: formatCount(activeBucket.total_engagement, locale),
                          pct: formatSignedRate(activeBucket.engagement_change_pct),
                        })}
                      </span>
                      <span className="text-text-secondary">
                        {t("historyAnalytics.byTime.readoutEr", {
                          value: formatRate(activeBucket.median_er),
                          pct: formatSignedRate(activeBucket.median_er_change_pct),
                        })}
                      </span>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {/* Period-over-period trend table */}
          <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
            <table className="w-full min-w-[680px] text-body-2-regular">
              <thead>
                <tr className="text-caption-1-medium text-text-tertiary">
                  <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.period")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.posts")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.postsDelta")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.engagement")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.engagementPop")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
                  <th className="py-1.5 ps-2 text-end font-medium">{t("historyAnalytics.columns.erPop")}</th>
                </tr>
              </thead>
              <tbody>
                {[...trend].reverse().map((bucket) => (
                  <tr key={bucket.period_start} className="border-t border-separator-border text-text-primary tabular-nums">
                    <td className="py-2 pe-3 whitespace-nowrap">
                      <span className="inline-flex items-center gap-1.5 font-medium">
                        {formatDay(bucket.period_start, locale)} – {formatDay(bucket.period_end, locale)}
                        {bucket.incomplete && (
                          <Chip variant="caption" color="yellow" title={t("historyAnalytics.incompleteHint")}>
                            {t("historyAnalytics.incomplete")}
                          </Chip>
                        )}
                      </span>
                    </td>
                    <td className="px-2 py-2 text-end">{bucket.posts.toLocaleString(locale)}</td>
                    <td className="px-2 py-2 text-end text-text-secondary">
                      {formatSignedCount(bucket.posts_delta, locale)}
                      {bucket.posts_change_pct != null && (
                        <span className="ms-1 text-caption-1-regular text-text-tertiary">
                          ({formatSignedRate(bucket.posts_change_pct)})
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-2 text-end">{formatCount(bucket.total_engagement, locale)}</td>
                    <td className="px-2 py-2 text-end text-text-secondary">
                      {formatSignedRate(bucket.engagement_change_pct)}
                    </td>
                    <td className="px-2 py-2 text-end font-semibold">{formatRate(bucket.median_er)}</td>
                    <td className="py-2 ps-2 text-end text-text-secondary">
                      {formatSignedRate(bucket.median_er_change_pct)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

/** Weekday × Hour heatmap respecting the strict `sufficient_sample` (< 20 posts) guard (docs/06 §4.5). */
function WeekdayHourHeatmapSection({ heatmap }: { heatmap: WeekdayHourHeatmapOut }) {
  const { t, locale } = useI18n();
  const [view, setView] = useState<"chart" | "table">("chart");
  const [activeKey, setActiveKey] = useState<string | null>(null);

  const grid = useMemo(() => {
    const map = new Map<string, WeekdayHourCell>();
    let maxEr = 0;
    for (const cell of heatmap.cells) {
      map.set(`${cell.weekday}-${cell.hour}`, cell);
      if (cell.median_er != null && cell.median_er > maxEr) maxEr = cell.median_er;
    }
    const bestSet = new Set(
      heatmap.sufficient_sample ? heatmap.best_slots.map((s) => `${s.weekday}-${s.hour}`) : [],
    );
    return { map, maxEr, bestSet };
  }, [heatmap]);

  const activeCell = activeKey ? grid.map.get(activeKey) ?? null : null;

  return (
    <div className="flex flex-col gap-3 border-t border-separator-border pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-col gap-0.5">
          <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.heatmap.title")}</h3>
          <p className="text-caption-1-regular text-text-tertiary">
            {t("historyAnalytics.heatmap.subtitle", {
              tz: heatmap.timezone,
              sample: heatmap.sample_size,
              total: heatmap.total_posts,
            })}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {view === "chart" && <HeatmapLegend />}
          <SegmentedControl
            aria-label={t("accountAnalytics.curve.viewAria")}
            selectedKeys={[view]}
            onSelectionChange={(keys) => {
              const [next] = [...keys];
              if (next === "chart" || next === "table") setView(next);
            }}
          >
            <SegmentedControlItem id="chart">{t("accountAnalytics.curve.chartView")}</SegmentedControlItem>
            <SegmentedControlItem id="table">{t("accountAnalytics.curve.tableView")}</SegmentedControlItem>
          </SegmentedControl>
        </div>
      </div>

      {/* Strict < 20 sample guard banner (docs/06 §4.5) */}
      {!heatmap.sufficient_sample ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-xl bg-status-yellow-background px-3.5 py-2.5 text-status-yellow-text"
        >
          <RiErrorWarningLine className="mt-0.5 size-4 shrink-0" aria-hidden />
          <p className="text-body-2-regular">
            {t("historyAnalytics.heatmap.insufficientSample", {
              sample: heatmap.sample_size,
              min: heatmap.min_sample_size,
            })}
          </p>
        </div>
      ) : heatmap.best_slots.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 rounded-xl bg-status-lime-background px-3.5 py-2.5 text-status-lime-text">
          <RiTimeLine className="size-4 shrink-0" aria-hidden />
          <span className="text-body-2-semibold">{t("historyAnalytics.heatmap.bestSlotsHeading")}</span>
          <div className="flex flex-wrap items-center gap-1.5">
            {heatmap.best_slots.map((slot) => (
              <Chip key={`${slot.weekday}-${slot.hour}`} variant="caption" color="lime">
                {t(WEEKDAY_KEYS[slot.weekday])} {formatHour(slot.hour)} · {formatRate(slot.median_er)} (
                {slot.posts_with_er})
              </Chip>
            ))}
          </div>
        </div>
      ) : null}

      {heatmap.cells.length === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-6 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("historyAnalytics.heatmap.empty")}
        </p>
      ) : view === "chart" ? (
        <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3.5 shadow-xs dark:bg-background-tertiary-default">
          <div className="overflow-x-auto">
            <div className="min-w-[680px]">
              {/* Hour column header */}
              <div className="mb-1 grid grid-cols-[52px_repeat(24,minmax(0,1fr))] gap-1 text-center text-[10px] text-text-tertiary tabular-nums">
                <span />
                {HOURS.map((h) => (
                  <span key={h}>{h % 2 === 0 ? String(h).padStart(2, "0") : ""}</span>
                ))}
              </div>
              {/* 7 weekday rows */}
              <div className="flex flex-col gap-1" onMouseLeave={() => setActiveKey(null)}>
                {WEEKDAY_KEYS.map((dayKey, wd) => (
                  <div key={wd} className="grid grid-cols-[52px_repeat(24,minmax(0,1fr))] items-center gap-1">
                    <span className="pe-1 text-caption-1-medium text-text-secondary">{t(dayKey)}</span>
                    {HOURS.map((hour) => {
                      const key = `${wd}-${hour}`;
                      const cell = grid.map.get(key);
                      const isBest = grid.bestSet.has(key);
                      const level = cell ? sequentialLevel(cell.median_er, grid.maxEr) : 0;
                      const label = cell
                        ? t("historyAnalytics.heatmap.cellAria", {
                            weekday: t(dayKey),
                            hour: formatHour(hour),
                            posts: cell.posts,
                            er: formatRate(cell.median_er),
                          })
                        : t("historyAnalytics.heatmap.cellEmptyAria", {
                            weekday: t(dayKey),
                            hour: formatHour(hour),
                          });

                      return (
                        <button
                          key={hour}
                          type="button"
                          aria-label={label}
                          title={label}
                          onMouseEnter={() => setActiveKey(cell ? key : null)}
                          onFocus={() => setActiveKey(cell ? key : null)}
                          style={cell ? sequentialStyle(level) : undefined}
                          className={cx(
                            "flex h-7 items-center justify-center rounded-sm text-[10px] font-medium tabular-nums outline-none transition-transform focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                            !cell && "bg-background-secondary-default text-text-tertiary",
                            isBest && "ring-2 ring-accent-500",
                          )}
                        >
                          {cell ? cell.posts : ""}
                        </button>
                      );
                    })}
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="flex min-h-6 flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-2 text-caption-1-regular">
            {activeCell ? (
              <span className="text-text-primary tabular-nums">
                {t("historyAnalytics.heatmap.readout", {
                  weekday: t(WEEKDAY_KEYS[activeCell.weekday]),
                  hour: formatHour(activeCell.hour),
                  posts: activeCell.posts,
                  erCount: activeCell.posts_with_er,
                  er: formatRate(activeCell.median_er),
                })}
              </span>
            ) : (
              <span className="text-text-tertiary">{t("historyAnalytics.heatmap.hoverHint")}</span>
            )}
            <span className="text-text-tertiary">{heatmap.timezone}</span>
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
          <table className="w-full min-w-[460px] text-body-2-regular">
            <thead>
              <tr className="text-caption-1-medium text-text-tertiary">
                <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.heatmap.slotColumn")}</th>
                <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.posts")}</th>
                <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.heatmap.erSamples")}</th>
                <th className="py-1.5 ps-2 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
              </tr>
            </thead>
            <tbody>
              {heatmap.cells.map((cell) => {
                const isBest = grid.bestSet.has(`${cell.weekday}-${cell.hour}`);
                return (
                  <tr key={`${cell.weekday}-${cell.hour}`} className="border-t border-separator-border text-text-primary tabular-nums">
                    <td className="py-1.5 pe-3">
                      <span className="inline-flex items-center gap-1.5 font-medium">
                        {t(WEEKDAY_KEYS[cell.weekday])} {formatHour(cell.hour)}
                        {isBest && (
                          <Chip variant="caption" color="lime">
                            {t("historyAnalytics.heatmap.bestBadge")}
                          </Chip>
                        )}
                      </span>
                    </td>
                    <td className="px-2 py-1.5 text-end">{cell.posts.toLocaleString(locale)}</td>
                    <td className="px-2 py-1.5 text-end text-text-secondary">
                      {cell.posts_with_er.toLocaleString(locale)}
                    </td>
                    <td className="py-1.5 ps-2 text-end font-semibold">{formatRate(cell.median_er)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** 3× / 0.3× ER anomaly list with `AppLink`s to contents, accounts, and publish targets (docs/06 §4.6). */
function ErAnomaliesSection({
  anomalies,
  platforms,
}: {
  anomalies: readonly ErAnomalyItem[];
  platforms: readonly Platform[];
}) {
  const { t, locale } = useI18n();

  return (
    <div className="flex flex-col gap-2.5 border-t border-separator-border pt-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.anomalies.title")}</h3>
        {anomalies.length > 0 && (
          <Chip variant="caption" color="yellow">
            {anomalies.length}
          </Chip>
        )}
      </div>
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("historyAnalytics.anomalies.subtitle")}</p>

      {anomalies.length === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-5 text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("historyAnalytics.anomalies.empty")}
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {anomalies.map((item) => {
            const plat = platforms.find((p) => p.code === item.platform_code);
            const high = item.kind === "high";
            return (
              <li
                key={item.target_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-background-primary-default px-3.5 py-3 shadow-xs dark:bg-background-tertiary-default"
              >
                <div className="flex min-w-0 flex-1 items-start gap-2.5">
                  <PlatformMark code={item.platform_code} platform={plat} size="sm" className="mt-0.5" />
                  <div className="flex min-w-0 flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Chip variant="caption" color={high ? "lime" : "rose"} className="gap-0.5">
                        {high ? (
                          <RiArrowUpLine className="size-3" aria-hidden />
                        ) : (
                          <RiArrowDownLine className="size-3" aria-hidden />
                        )}
                        {t(high ? "historyAnalytics.anomalies.high" : "historyAnalytics.anomalies.low")}
                      </Chip>
                      <AppLink
                        href={`/contents/${encodeURIComponent(item.content_id)}`}
                        className="truncate text-body-2-semibold text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                      >
                        {item.content_title || t("contents.untitled")}
                      </AppLink>
                      {item.post_url && (
                        <a
                          href={item.post_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          aria-label={t("publish.target.openPost")}
                          className="text-foreground-icon-tertiary hover:text-text-primary"
                        >
                          <RiExternalLinkLine className="size-3.5" aria-hidden />
                        </a>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption-1-regular text-text-tertiary">
                      <span>{platformName(plat, item.platform_code, locale)}</span>
                      <span>·</span>
                      <AppLink
                        href={`/accounts/${encodeURIComponent(item.account_id)}`}
                        className="outline-none hover:text-text-primary hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                      >
                        {item.account_name}
                      </AppLink>
                      <span>·</span>
                      <span>{formatDate(item.published_at, locale)}</span>
                      <span>·</span>
                      <span>
                        {t(WINDOW_LABEL[item.window_kind])} / {t(SOURCE_LABEL[item.source])}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="flex shrink-0 flex-col items-end gap-0.5 text-end tabular-nums">
                  <div className="flex items-center gap-1.5">
                    <span className="text-body-semibold text-text-primary">{formatRate(item.er)}</span>
                    <Chip variant="caption" color={high ? "lime" : "rose"}>
                      {item.ratio.toFixed(2)}×
                    </Chip>
                  </div>
                  <span className="text-caption-1-regular text-text-tertiary">
                    {t("historyAnalytics.anomalies.baseline", {
                      baseline: formatRate(item.baseline_median_er),
                      samples: item.baseline_sample_size,
                    })}
                  </span>
                  <AppLink
                    href={`/publish/${encodeURIComponent(item.job_id)}?target=${encodeURIComponent(item.target_id)}`}
                    className="text-caption-1-medium text-text-secondary underline underline-offset-2 outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                  >
                    {t("historyAnalytics.anomalies.inspectTarget")}
                  </AppLink>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function ByTimeSection({
  data,
  platforms,
  granularity,
  onGranularityChange,
}: {
  data: TimeDimensionOut;
  platforms: readonly Platform[];
  granularity: TimeGranularity;
  onGranularityChange: (next: TimeGranularity) => void;
}) {
  const { t } = useI18n();
  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          <span>{t("historyAnalytics.byTime.title")}</span>
          {data.anomalies.length > 0 && (
            <Chip variant="caption" color="yellow" className="gap-1">
              <RiAlertLine className="size-3" aria-hidden />
              {t("historyAnalytics.anomalies.badge", { count: data.anomalies.length })}
            </Chip>
          )}
        </span>
      }
    >
      <TimeTrendSection
        trend={data.trend}
        granularity={granularity}
        onGranularityChange={onGranularityChange}
      />
      <WeekdayHourHeatmapSection heatmap={data.heatmap} />
      <ErAnomaliesSection anomalies={data.anomalies} platforms={platforms} />
    </Panel>
  );
}
