"use client";

import { RiArrowDownLine, RiArrowRightUpLine, RiArrowUpLine, RiSubtractLine } from "@remixicon/react";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { formatDate } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { platformName, type Platform, type TopicSeriesItem, type TopicSeriesPoint } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AppLink } from "../link";
import { Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { formatRate } from "./numbers";

type TrendDirection = TopicSeriesItem["trend_direction"];

const TREND_META: Record<
  TrendDirection,
  { label: MessageKey; color: "lime" | "rose" | "soft" | "neutral" }
> = {
  up: { label: "historyAnalytics.series.trend.up", color: "lime" },
  down: { label: "historyAnalytics.series.trend.down", color: "rose" },
  flat: { label: "historyAnalytics.series.trend.flat", color: "soft" },
  insufficient: { label: "historyAnalytics.series.trend.insufficient", color: "neutral" },
};

export function SeriesTrendChip({ direction }: { direction: TrendDirection }) {
  const { t } = useI18n();
  const meta = TREND_META[direction];
  return (
    <Chip variant="caption" color={meta.color} className="gap-0.5">
      {direction === "up" && <RiArrowUpLine className="size-3" aria-hidden />}
      {direction === "down" && <RiArrowDownLine className="size-3" aria-hidden />}
      {direction === "flat" && <RiSubtractLine className="size-3" aria-hidden />}
      {t(meta.label)}
    </Chip>
  );
}

const CHART_W = 520;
const CHART_H = 156;
const CHART_PAD = { top: 14, right: 16, bottom: 26, left: 48 };
const PLOT_W = CHART_W - CHART_PAD.left - CHART_PAD.right;
const PLOT_H = CHART_H - CHART_PAD.top - CHART_PAD.bottom;

interface PlottedPoint {
  index: number;
  point: TopicSeriesPoint;
  x: number;
  y: number;
  er: number;
}

/**
 * Semantic-token SVG ER progression chart for one topic series (`>= 3` contents).
 * Missing `median_er` breaks the line segment so gaps are never plotted as 0 (docs/06 §8, docs/10 §6).
 */
function TopicSeriesChart({
  series,
  platforms,
  compact = false,
}: {
  series: TopicSeriesItem;
  platforms: readonly Platform[];
  compact?: boolean;
}) {
  const { t, locale } = useI18n();
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const chart = useMemo(() => {
    const pts = series.points;
    const validErs = pts.map((p) => p.median_er).filter((v): v is number => v != null);
    const maxRaw = validErs.length > 0 ? Math.max(...validErs) : 0.05;
    const yMax = maxRaw <= 0 ? 0.05 : Math.ceil(maxRaw * 100 * 1.15) / 100;
    const yTicks = [0, yMax / 2, yMax];

    const xFor = (i: number) =>
      pts.length <= 1 ? CHART_PAD.left + PLOT_W / 2 : CHART_PAD.left + (i / (pts.length - 1)) * PLOT_W;
    const yFor = (er: number) => CHART_PAD.top + PLOT_H - (er / Math.max(yMax, 0.0001)) * PLOT_H;

    const segments: PlottedPoint[][] = [];
    let current: PlottedPoint[] = [];
    pts.forEach((pt, idx) => {
      if (pt.median_er == null) {
        if (current.length > 0) {
          segments.push(current);
          current = [];
        }
        return;
      }
      current.push({
        index: idx,
        point: pt,
        x: xFor(idx),
        y: yFor(pt.median_er),
        er: pt.median_er,
      });
    });
    if (current.length > 0) segments.push(current);

    return { pts, validCount: validErs.length, yMax, yTicks, xFor, yFor, segments };
  }, [series.points]);

  if (chart.validCount === 0) {
    return (
      <p className="rounded-lg bg-background-secondary-default px-3 py-4 text-center text-caption-1-regular text-text-tertiary">
        {t("historyAnalytics.series.noEr")}
      </p>
    );
  }

  const activePoint = activeIndex != null ? chart.pts[activeIndex] ?? null : null;

  return (
    <div className="flex flex-col gap-1.5">
      <svg
        role="img"
        aria-label={t("historyAnalytics.series.chartAria", { topic: series.topic })}
        viewBox={`0 0 ${CHART_W} ${CHART_H}`}
        className={cx("w-full select-none", compact ? "h-28" : "h-auto")}
        onMouseLeave={() => setActiveIndex(null)}
      >
        {chart.yTicks.map((tick, idx) => {
          const y = chart.yFor(tick);
          return (
            <g key={idx}>
              <line
                x1={CHART_PAD.left}
                y1={y}
                x2={CHART_W - CHART_PAD.right}
                y2={y}
                stroke="var(--viz-grid)"
                strokeWidth={1}
              />
              <text
                x={CHART_PAD.left - 6}
                y={y + 4}
                textAnchor="end"
                fill="var(--viz-tick)"
                fontSize={10}
                className="tabular-nums"
              >
                {formatRate(tick)}
              </text>
            </g>
          );
        })}

        <line
          x1={CHART_PAD.left}
          y1={CHART_PAD.top + PLOT_H}
          x2={CHART_W - CHART_PAD.right}
          y2={CHART_PAD.top + PLOT_H}
          stroke="var(--viz-axis)"
          strokeWidth={1}
        />

        {chart.pts.map((pt, idx) => {
          const showLabel =
            chart.pts.length <= 6 || idx === 0 || idx === chart.pts.length - 1 || idx === Math.floor(chart.pts.length / 2);
          if (!showLabel) return null;
          return (
            <text
              key={pt.content_id}
              x={chart.xFor(idx)}
              y={CHART_H - 8}
              textAnchor={idx === 0 ? "start" : idx === chart.pts.length - 1 ? "end" : "middle"}
              fill="var(--viz-tick)"
              fontSize={10}
            >
              {formatDate(pt.published_at, locale)}
            </text>
          );
        })}

        {chart.segments.map((seg, segIdx) => {
          const path = seg
            .map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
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
              {seg.map((p) => {
                const isActive = activeIndex === p.index;
                return (
                  <circle
                    key={p.point.content_id}
                    cx={p.x}
                    cy={p.y}
                    r={isActive ? 5 : 3.5}
                    fill="var(--viz-1)"
                    stroke="var(--color-background-primary-default)"
                    strokeWidth={1.5}
                  />
                );
              })}
            </g>
          );
        })}

        {chart.pts.map((pt, idx) => {
          const x = chart.xFor(idx);
          const prevX = idx > 0 ? chart.xFor(idx - 1) : CHART_PAD.left;
          const nextX = idx < chart.pts.length - 1 ? chart.xFor(idx + 1) : CHART_W - CHART_PAD.right;
          const left = idx === 0 ? CHART_PAD.left : (prevX + x) / 2;
          const right = idx === chart.pts.length - 1 ? CHART_W - CHART_PAD.right : (x + nextX) / 2;
          return (
            <rect
              key={pt.content_id}
              x={left}
              y={CHART_PAD.top}
              width={Math.max(8, right - left)}
              height={PLOT_H}
              fill="transparent"
              tabIndex={0}
              aria-label={`${pt.content_title || t("contents.untitled")}: ${formatRate(pt.median_er)}`}
              onMouseEnter={() => setActiveIndex(idx)}
              onFocus={() => setActiveIndex(idx)}
              className="outline-none"
            />
          );
        })}
      </svg>

      {activePoint && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-background-secondary-default px-2.5 py-1.5 text-caption-1-regular">
          <AppLink
            href={`/contents/${encodeURIComponent(activePoint.content_id)}`}
            className="min-w-0 truncate font-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          >
            {activePoint.content_title || t("contents.untitled")}
          </AppLink>
          <span className="flex shrink-0 items-center gap-2 text-text-secondary tabular-nums">
            <span>{formatDate(activePoint.published_at, locale)}</span>
            <span className="font-medium text-text-primary">{formatRate(activePoint.median_er)}</span>
            {activePoint.best_platform && (
              <span className="text-text-tertiary">
                {platformName(
                  platforms.find((p) => p.code === activePoint.best_platform),
                  activePoint.best_platform,
                  locale,
                )}
              </span>
            )}
          </span>
        </div>
      )}
    </div>
  );
}

/** Detailed Series Performance cards used inside Dimension 3 (`/analytics/history`). */
export function TopicSeriesCards({
  series,
  platforms,
}: {
  series: readonly TopicSeriesItem[];
  platforms: readonly Platform[];
}) {
  const { t, locale } = useI18n();
  const [view, setView] = useState<"chart" | "table">("chart");

  if (series.length === 0) {
    return (
      <p className="rounded-xl bg-background-primary-default px-4 py-5 text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
        {t("historyAnalytics.series.empty")}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-caption-1-regular text-text-tertiary">{t("historyAnalytics.series.subtitle")}</p>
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

      <div className="grid gap-3 lg:grid-cols-2">
        {series.map((item) => (
          <article
            key={item.topic}
            className="flex min-w-0 flex-col gap-3 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-tertiary-default"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="flex min-w-0 flex-col gap-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h4 className="truncate text-body-semibold text-text-primary">#{item.topic}</h4>
                  <Chip variant="caption" color="soft">
                    {t("historyAnalytics.series.contentCount", { count: item.content_count })}
                  </Chip>
                </div>
                <span className="text-caption-1-regular text-text-tertiary tabular-nums">
                  {t("overview.medianEr", { value: formatRate(item.median_er) })}
                </span>
              </div>
              <SeriesTrendChip direction={item.trend_direction} />
            </div>

            {view === "chart" ? (
              <TopicSeriesChart series={item} platforms={platforms} />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[360px] text-caption-1-regular">
                  <thead>
                    <tr className="text-text-tertiary">
                      <th className="py-1 pe-2 text-start font-medium">{t("historyAnalytics.columns.content")}</th>
                      <th className="px-2 py-1 text-start font-medium">{t("historyAnalytics.columns.publishedAt")}</th>
                      <th className="px-2 py-1 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
                      <th className="py-1 ps-2 text-end font-medium">{t("historyAnalytics.columns.bestPlatform")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {item.points.map((pt) => {
                      const plat = pt.best_platform
                        ? platforms.find((p) => p.code === pt.best_platform)
                        : undefined;
                      return (
                        <tr key={pt.content_id} className="border-t border-separator-border text-text-primary">
                          <td className="max-w-[180px] truncate py-1.5 pe-2">
                            <AppLink
                              href={`/contents/${encodeURIComponent(pt.content_id)}`}
                              className="font-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                            >
                              {pt.content_title || t("contents.untitled")}
                            </AppLink>
                          </td>
                          <td className="px-2 py-1.5 whitespace-nowrap text-text-tertiary">
                            {formatDate(pt.published_at, locale)}
                          </td>
                          <td className="px-2 py-1.5 text-end font-medium tabular-nums">{formatRate(pt.median_er)}</td>
                          <td className="py-1.5 ps-2 text-end">
                            {pt.best_platform ? (
                              <span className="inline-flex items-center justify-end gap-1">
                                <PlatformMark code={pt.best_platform} platform={plat} size="sm" className="size-4 border-0 bg-transparent" />
                                <span>{platformName(plat, pt.best_platform, locale)}</span>
                              </span>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}

/** Overview insight card for `overview.cards.series` (docs/06 §5: topics with >= 3 published contents). */
export function OverviewSeriesPanel({
  series,
  platforms,
}: {
  series: readonly TopicSeriesItem[];
  platforms: readonly Platform[];
}) {
  const { t } = useI18n();
  const visible = series.slice(0, 4);

  return (
    <Panel
      title={
        <span className="flex flex-wrap items-center justify-between gap-2">
          <span>{t("overview.series.title")}</span>
          <AppLink
            href="/analytics/history?tab=topic"
            className="inline-flex items-center gap-0.5 text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          >
            {t("overview.series.viewAll")}
            <RiArrowRightUpLine className="size-3.5" aria-hidden />
          </AppLink>
        </span>
      }
    >
      {visible.length === 0 ? (
        <p className="text-body-2-regular text-text-tertiary">{t("overview.series.empty")}</p>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {visible.map((item) => (
            <div
              key={item.topic}
              className="flex min-w-0 flex-col gap-2 rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-body-2-semibold text-text-primary">#{item.topic}</span>
                  <Chip variant="caption" color="soft">
                    {t("historyAnalytics.series.contentCount", { count: item.content_count })}
                  </Chip>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="text-caption-1-medium text-text-secondary tabular-nums">
                    {formatRate(item.median_er)}
                  </span>
                  <SeriesTrendChip direction={item.trend_direction} />
                </div>
              </div>
              <TopicSeriesChart series={item} platforms={platforms} compact />
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}
