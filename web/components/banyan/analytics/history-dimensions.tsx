"use client";

import {
  RiErrorWarningLine,
  RiExternalLinkLine,
  RiMagicLine,
  RiTrophyLine,
} from "@remixicon/react";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { formatDate } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  FORMAT_CODES,
  platformName,
  type ContentComparisonItem,
  type ContentPlatformCell,
  type FormatCode,
  type FormatDimensionOut,
  type Platform,
  type PlatformFormatCell,
  type PlatformSummaryItem,
  type TopicDimensionOut,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { contentTypeLabel } from "../contents/labels";
import { AppLink } from "../link";
import { Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { formatCount, formatRate } from "./numbers";
import { TopicSeriesCards } from "./topic-series";

const SERIES_COLORS = [
  "var(--viz-1)",
  "var(--viz-2)",
  "var(--viz-3)",
  "var(--color-status-purple-text)",
  "var(--color-status-cyan-text)",
  "var(--color-status-rose-text)",
] as const;

const FORMAT_LABELS: Record<FormatCode, MessageKey> = {
  dynamic: "historyAnalytics.formats.dynamic",
  article: "historyAnalytics.formats.article",
  video: "historyAnalytics.formats.video",
  x_thread: "historyAnalytics.formats.x_thread",
};

/** Map a non-null ER to a 1..4 sequential color bucket (0 for missing ER). */
export function sequentialLevel(er: number | null | undefined, maxEr: number): 0 | 1 | 2 | 3 | 4 {
  if (er == null || maxEr <= 0) return 0;
  const ratio = Math.max(0, Math.min(1, er / maxEr));
  if (ratio <= 0.25) return 1;
  if (ratio <= 0.5) return 2;
  if (ratio <= 0.75) return 3;
  return 4;
}

export function sequentialStyle(level: 0 | 1 | 2 | 3 | 4) {
  return {
    backgroundColor: `var(--viz-seq-${level})`,
    color: `var(--viz-seq-ink-${level})`,
  };
}

function orderPlatforms(codes: Iterable<string>, platforms: readonly Platform[]): string[] {
  const rank = new Map(platforms.map((p, i) => [p.code, i]));
  return [...new Set(codes)].sort((a, b) => {
    const ra = rank.get(a) ?? 999;
    const rb = rank.get(b) ?? 999;
    return ra !== rb ? ra - rb : a.localeCompare(b);
  });
}

// --- Dimension 1: By Content (cross-platform comparison) -----------------------------------------

export function ByContentSection({
  items,
  platforms,
}: {
  items: readonly ContentComparisonItem[];
  platforms: readonly Platform[];
}) {
  const { t, locale } = useI18n();

  const platformCodes = useMemo(() => {
    const codes: string[] = [];
    for (const item of items) {
      for (const cell of item.platforms) codes.push(cell.platform_code);
    }
    return orderPlatforms(codes, platforms);
  }, [items, platforms]);

  return (
    <Panel title={t("historyAnalytics.byContent.title")}>
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("historyAnalytics.byContent.subtitle")}</p>

      {items.length === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-6 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("historyAnalytics.byContent.empty")}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
          <table className="w-full min-w-[680px] text-body-2-regular">
            <thead>
              <tr className="text-caption-1-medium text-text-tertiary">
                <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.content")}</th>
                {platformCodes.map((code) => {
                  const plat = platforms.find((p) => p.code === code);
                  return (
                    <th key={code} className="min-w-[148px] px-2 py-1.5 text-end font-medium">
                      <span className="inline-flex items-center justify-end gap-1.5">
                        <PlatformMark code={code} platform={plat} size="sm" className="size-4 border-0 bg-transparent" />
                        <span>{platformName(plat, code, locale)}</span>
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const byCode = new Map<string, ContentPlatformCell[]>();
                for (const cell of item.platforms) {
                  const list = byCode.get(cell.platform_code);
                  if (list) list.push(cell);
                  else byCode.set(cell.platform_code, [cell]);
                }
                return (
                  <tr key={item.content_id} className="border-t border-separator-border align-top text-text-primary">
                    <td className="max-w-[300px] py-2.5 pe-3">
                      <div className="flex min-w-0 flex-col gap-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <AppLink
                            href={`/contents/${encodeURIComponent(item.content_id)}`}
                            className="truncate text-body-2-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                          >
                            {item.title || t("contents.untitled")}
                          </AppLink>
                          {item.incomplete && (
                            <Chip
                              variant="caption"
                              color="yellow"
                              className="gap-0.5"
                              title={t("historyAnalytics.incompleteHint")}
                            >
                              <RiErrorWarningLine className="size-3" aria-hidden />
                              {t("historyAnalytics.incomplete")}
                            </Chip>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 text-caption-1-regular text-text-tertiary">
                          <span>{t(contentTypeLabel(item.content_type))}</span>
                          <span>·</span>
                          <span>{formatDate(item.published_at, locale)}</span>
                          {item.topics.slice(0, 3).map((topic) => (
                            <Chip key={topic} variant="caption" color="soft" className="py-0">
                              #{topic}
                            </Chip>
                          ))}
                        </div>
                      </div>
                    </td>
                    {platformCodes.map((code) => {
                      const cells = byCode.get(code) ?? [];
                      if (cells.length === 0) {
                        return (
                          <td key={code} className="px-2 py-2.5 text-end text-text-tertiary">
                            —
                          </td>
                        );
                      }
                      return (
                        <td key={code} className="px-2 py-2.5 text-end">
                          <div className="flex flex-col items-end gap-2">
                            {cells.map((cell) => {
                              const winner = item.winner_target_id === cell.target_id;
                              const m = cell.metrics;
                              return (
                                <div key={cell.target_id} className="flex flex-col items-end gap-0.5 tabular-nums">
                                  <div className="flex items-center justify-end gap-1">
                                    {winner ? (
                                      <Chip
                                        variant="caption"
                                        color="lime"
                                        className="gap-1"
                                        title={t("historyAnalytics.byContent.winner")}
                                      >
                                        <RiTrophyLine className="size-3" aria-hidden />
                                        {formatRate(m?.er)}
                                        <span className="sr-only">{t("historyAnalytics.byContent.winner")}</span>
                                      </Chip>
                                    ) : (
                                      <span className="text-body-2-semibold text-text-primary">
                                        {formatRate(m?.er)}
                                      </span>
                                    )}
                                    {cell.post_url && (
                                      <a
                                        href={cell.post_url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        aria-label={t("publish.target.openPost")}
                                        className="text-foreground-icon-tertiary hover:text-text-primary"
                                      >
                                        <RiExternalLinkLine className="size-3.5" aria-hidden />
                                      </a>
                                    )}
                                  </div>
                                  {m ? (
                                    <span className="text-caption-1-regular text-text-tertiary">
                                      {t("historyAnalytics.byContent.cellCounts", {
                                        views: formatCount(m.views, locale),
                                        likes: formatCount(m.likes, locale),
                                      })}
                                    </span>
                                  ) : (
                                    <AppLink
                                      href={`/publish/${encodeURIComponent(cell.job_id)}?target=${encodeURIComponent(cell.target_id)}`}
                                      className="text-caption-1-medium text-text-secondary underline underline-offset-2 outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                                    >
                                      {t("overview.enterNumbers")}
                                    </AppLink>
                                  )}
                                  {cells.length > 1 && (
                                    <span className="max-w-[140px] truncate text-caption-1-regular text-text-tertiary">
                                      {cell.account_name}
                                    </span>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

// --- Dimension 2: By Platform (median ER, mean reference, totals & ER Boxplot SVG) ---------------

const BOX_W = 820;
const BOX_ROW_H = 44;
const BOX_PAD = { top: 18, right: 32, bottom: 34, left: 132 };

function nicePercentMax(maxVal: number): { max: number; ticks: number[] } {
  if (maxVal <= 0) return { max: 0.1, ticks: [0, 0.025, 0.05, 0.075, 0.1] };
  const pct = maxVal * 100;
  const rawStep = pct / 4;
  const mag = 10 ** Math.floor(Math.log10(Math.max(rawStep, 0.01)));
  const norm = rawStep / mag;
  const niceNorm = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  const stepPct = niceNorm * mag;
  const maxPct = Math.max(stepPct, Math.ceil(pct / stepPct) * stepPct);
  const ticks: number[] = [];
  for (let p = 0; p <= maxPct + stepPct * 0.001; p += stepPct) {
    ticks.push(p / 100);
  }
  return { max: maxPct / 100, ticks };
}

function PlatformBoxplotSvg({
  items,
  platforms,
}: {
  items: readonly PlatformSummaryItem[];
  platforms: readonly Platform[];
}) {
  const { t, locale } = useI18n();
  const [activeCode, setActiveCode] = useState<string | null>(null);

  const plot = useMemo(() => {
    const maxEr = Math.max(
      0,
      ...items.map((item) => Math.max(item.boxplot?.max ?? 0, item.mean_er ?? 0)),
    );
    const hasAnyBoxplot = items.some((item) => item.boxplot !== null);
    const scale = nicePercentMax(maxEr);
    const plotW = BOX_W - BOX_PAD.left - BOX_PAD.right;
    const height = BOX_PAD.top + Math.max(1, items.length) * BOX_ROW_H + BOX_PAD.bottom;
    const xFor = (er: number) => BOX_PAD.left + (er / Math.max(scale.max, 0.0001)) * plotW;
    return { hasAnyBoxplot, scale, plotW, height, xFor };
  }, [items]);

  const activeItem = activeCode ? items.find((i) => i.platform_code === activeCode) ?? null : null;

  if (!plot.hasAnyBoxplot) {
    return (
      <p className="rounded-xl bg-background-primary-default px-4 py-6 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
        {t("historyAnalytics.byPlatform.noBoxplot")}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
      <div className="flex flex-wrap items-center justify-between gap-2 text-caption-1-regular text-text-tertiary">
        <span>{t("historyAnalytics.byPlatform.boxplotHint")}</span>
        <span className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-3 w-0.5 bg-text-primary" aria-hidden />
            {t("historyAnalytics.byPlatform.legendMedian")}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="inline-block size-2 rotate-45 border border-text-primary bg-background-primary-default"
              aria-hidden
            />
            {t("historyAnalytics.byPlatform.legendMean")}
          </span>
        </span>
      </div>

      <svg
        role="img"
        aria-label={t("historyAnalytics.byPlatform.boxplotAria")}
        viewBox={`0 0 ${BOX_W} ${plot.height}`}
        className="h-auto w-full select-none"
        onMouseLeave={() => setActiveCode(null)}
      >
        {/* Vertical grid lines & X-axis ticks */}
        {plot.scale.ticks.map((tick, idx) => {
          const x = plot.xFor(tick);
          const bottomY = plot.height - BOX_PAD.bottom;
          return (
            <g key={idx}>
              <line x1={x} y1={BOX_PAD.top} x2={x} y2={bottomY} stroke="var(--viz-grid)" strokeWidth={1} />
              <text
                x={x}
                y={plot.height - 10}
                textAnchor="middle"
                fill="var(--viz-tick)"
                fontSize={11}
                className="tabular-nums"
              >
                {formatRate(tick)}
              </text>
            </g>
          );
        })}

        {/* Bottom baseline */}
        <line
          x1={BOX_PAD.left}
          y1={plot.height - BOX_PAD.bottom}
          x2={BOX_W - BOX_PAD.right}
          y2={plot.height - BOX_PAD.bottom}
          stroke="var(--viz-axis)"
          strokeWidth={1}
        />

        {/* Rows */}
        {items.map((item, idx) => {
          const plat = platforms.find((p) => p.code === item.platform_code);
          const label = platformName(plat, item.platform_code, locale);
          const color = SERIES_COLORS[idx % SERIES_COLORS.length];
          const cy = BOX_PAD.top + idx * BOX_ROW_H + BOX_ROW_H / 2;
          const box = item.boxplot;
          const isActive = activeCode === item.platform_code;

          return (
            <g
              key={item.platform_code}
              tabIndex={0}
              aria-label={t("historyAnalytics.byPlatform.rowAria", {
                platform: label,
                median: formatRate(item.median_er),
                count: item.posts_with_er,
              })}
              onMouseEnter={() => setActiveCode(item.platform_code)}
              onFocus={() => setActiveCode(item.platform_code)}
              className="outline-none"
            >
              <rect
                x={4}
                y={BOX_PAD.top + idx * BOX_ROW_H + 2}
                width={BOX_W - 8}
                height={BOX_ROW_H - 4}
                rx={8}
                fill={isActive ? "var(--color-background-secondary-hover)" : "transparent"}
              />
              <text
                x={BOX_PAD.left - 10}
                y={cy + 4}
                textAnchor="end"
                fill="var(--color-text-primary)"
                fontSize={12}
                fontWeight={isActive ? 600 : 500}
              >
                {label}
              </text>

              {box ? (
                <>
                  {/* Min-to-Max whisker */}
                  <line
                    x1={plot.xFor(box.min)}
                    y1={cy}
                    x2={plot.xFor(box.max)}
                    y2={cy}
                    stroke={color}
                    strokeWidth={2}
                  />
                  {/* End caps */}
                  <line
                    x1={plot.xFor(box.min)}
                    y1={cy - 7}
                    x2={plot.xFor(box.min)}
                    y2={cy + 7}
                    stroke={color}
                    strokeWidth={2}
                  />
                  <line
                    x1={plot.xFor(box.max)}
                    y1={cy - 7}
                    x2={plot.xFor(box.max)}
                    y2={cy + 7}
                    stroke={color}
                    strokeWidth={2}
                  />
                  {/* IQR Box (Q1 to Q3); center narrow box cleanly when Q1 === Q3 */}
                  <rect
                    x={plot.xFor(box.q3) - plot.xFor(box.q1) < 4 ? plot.xFor(box.q1) - 2 : plot.xFor(box.q1)}
                    y={cy - 10}
                    width={Math.max(4, plot.xFor(box.q3) - plot.xFor(box.q1))}
                    height={20}
                    rx={4}
                    fill={color}
                    fillOpacity={0.22}
                    stroke={color}
                    strokeWidth={2}
                  />
                  {/* Median vertical bar */}
                  <line
                    x1={plot.xFor(box.median)}
                    y1={cy - 11}
                    x2={plot.xFor(box.median)}
                    y2={cy + 11}
                    stroke={color}
                    strokeWidth={3}
                  />
                  {/* Reference mean diamond */}
                  {item.mean_er != null && (
                    <polygon
                      points={`${plot.xFor(item.mean_er)},${cy - 4.5} ${plot.xFor(item.mean_er) + 4.5},${cy} ${plot.xFor(item.mean_er)},${cy + 4.5} ${plot.xFor(item.mean_er) - 4.5},${cy}`}
                      fill="var(--color-background-primary-default)"
                      stroke="var(--color-text-primary)"
                      strokeWidth={1.5}
                    />
                  )}
                </>
              ) : (
                <text x={BOX_PAD.left + 8} y={cy + 4} fill="var(--viz-tick)" fontSize={11}>
                  —
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {activeItem && activeItem.boxplot && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-separator-border pt-2 text-caption-1-regular tabular-nums">
          <span className="font-medium text-text-primary">
            {platformName(
              platforms.find((p) => p.code === activeItem.platform_code),
              activeItem.platform_code,
              locale,
            )}
          </span>
          <span className="text-text-secondary">
            {t("historyAnalytics.byPlatform.boxplotReadout", {
              count: activeItem.boxplot.count,
              min: formatRate(activeItem.boxplot.min),
              q1: formatRate(activeItem.boxplot.q1),
              median: formatRate(activeItem.boxplot.median),
              q3: formatRate(activeItem.boxplot.q3),
              max: formatRate(activeItem.boxplot.max),
              mean: formatRate(activeItem.mean_er),
            })}
          </span>
        </div>
      )}
    </div>
  );
}

export function ByPlatformSection({
  items,
  platforms,
}: {
  items: readonly PlatformSummaryItem[];
  platforms: readonly Platform[];
}) {
  const { t, locale } = useI18n();
  const [view, setView] = useState<"chart" | "table">("chart");

  return (
    <Panel
      title={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>{t("historyAnalytics.byPlatform.title")}</span>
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
      }
    >
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("historyAnalytics.byPlatform.subtitle")}</p>

      {items.length === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-6 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("historyAnalytics.byPlatform.empty")}
        </p>
      ) : (
        <div className="flex flex-col gap-3">
          {view === "chart" && <PlatformBoxplotSvg items={items} platforms={platforms} />}

          <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
            <table className="w-full min-w-[780px] text-body-2-regular">
              <thead>
                <tr className="text-caption-1-medium text-text-tertiary">
                  <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.platform")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.posts")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.meanEr")}</th>
                  {view === "table" && (
                    <>
                      <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.erMinMax")}</th>
                      <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.erIqr")}</th>
                    </>
                  )}
                  <th className="px-2 py-1.5 text-end font-medium">{t("metrics.field.views")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("metrics.field.likes")}</th>
                  <th className="py-1.5 ps-2 text-end font-medium">{t("historyAnalytics.columns.engagement")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const plat = platforms.find((p) => p.code === item.platform_code);
                  return (
                    <tr key={item.platform_code} className="border-t border-separator-border text-text-primary tabular-nums">
                      <td className="py-2 pe-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <PlatformMark code={item.platform_code} platform={plat} size="sm" />
                          <span className="font-medium">{platformName(plat, item.platform_code, locale)}</span>
                          {item.incomplete && (
                            <Chip
                              variant="caption"
                              color="yellow"
                              className="gap-0.5"
                              title={t("historyAnalytics.incompleteHint")}
                            >
                              <RiErrorWarningLine className="size-3" aria-hidden />
                              {t("historyAnalytics.incomplete")}
                            </Chip>
                          )}
                        </div>
                      </td>
                      <td className="px-2 py-2 text-end">
                        <span>{item.posts.toLocaleString(locale)}</span>
                        <span className="ms-1 text-caption-1-regular text-text-tertiary">
                          ({item.posts_with_er.toLocaleString(locale)})
                        </span>
                      </td>
                      <td className="px-2 py-2 text-end font-semibold">{formatRate(item.median_er)}</td>
                      <td className="px-2 py-2 text-end text-text-secondary">{formatRate(item.mean_er)}</td>
                      {view === "table" && (
                        <>
                          <td className="px-2 py-2 text-end text-caption-1-regular text-text-secondary">
                            {item.boxplot
                              ? `${formatRate(item.boxplot.min)} – ${formatRate(item.boxplot.max)}`
                              : "—"}
                          </td>
                          <td className="px-2 py-2 text-end text-caption-1-regular text-text-secondary">
                            {item.boxplot
                              ? `${formatRate(item.boxplot.q1)} – ${formatRate(item.boxplot.q3)}`
                              : "—"}
                          </td>
                        </>
                      )}
                      <td className="px-2 py-2 text-end">{formatCount(item.total_views, locale)}</td>
                      <td className="px-2 py-2 text-end">{formatCount(item.total_likes, locale)}</td>
                      <td className="py-2 ps-2 text-end">{formatCount(item.total_engagement, locale)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Panel>
  );
}

// --- Dimension 3: By Topic, Tag & Series Performance (>= 3 contents) -----------------------------

export function ByTopicSection({
  data,
  platforms,
  onOpenSuggest,
}: {
  data: TopicDimensionOut;
  platforms: readonly Platform[];
  onOpenSuggest?: () => void;
}) {
  const { t, locale } = useI18n();

  return (
    <Panel
      title={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>{t("historyAnalytics.byTopic.title")}</span>
          {onOpenSuggest && (
            <Button size="xs" variant="secondary" leadingIcon={RiMagicLine} onClick={onOpenSuggest}>
              {t("topicSuggestions.trigger")}
            </Button>
          )}
        </div>
      }
    >
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("historyAnalytics.byTopic.subtitle")}</p>

      {/* 3a. Topics table */}
      <div className="flex flex-col gap-2">
        <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.byTopic.topicsHeading")}</h3>
        {data.topics.length === 0 ? (
          <p className="rounded-xl bg-background-primary-default px-4 py-5 text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
            {t("historyAnalytics.byTopic.topicsEmpty")}
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
            <table className="w-full min-w-[680px] text-body-2-regular">
              <thead>
                <tr className="text-caption-1-medium text-text-tertiary">
                  <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.topic")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.contents")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.posts")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.meanEr")}</th>
                  <th className="px-2 py-1.5 text-start font-medium">{t("historyAnalytics.columns.bestPlatform")}</th>
                  <th className="py-1.5 ps-2 text-end font-medium">{t("historyAnalytics.columns.lastPublished")}</th>
                </tr>
              </thead>
              <tbody>
                {data.topics.map((topic) => {
                  const bestPlat = topic.best_platform
                    ? platforms.find((p) => p.code === topic.best_platform)
                    : undefined;
                  return (
                    <tr key={topic.topic} className="border-t border-separator-border text-text-primary tabular-nums">
                      <td className="py-2 pe-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-medium">#{topic.topic}</span>
                          {topic.incomplete && (
                            <Chip
                              variant="caption"
                              color="yellow"
                              className="gap-0.5"
                              title={t("historyAnalytics.incompleteHint")}
                            >
                              <RiErrorWarningLine className="size-3" aria-hidden />
                              {t("historyAnalytics.incomplete")}
                            </Chip>
                          )}
                        </div>
                      </td>
                      <td className="px-2 py-2 text-end">{topic.content_count.toLocaleString(locale)}</td>
                      <td className="px-2 py-2 text-end">{topic.post_count.toLocaleString(locale)}</td>
                      <td className="px-2 py-2 text-end font-semibold">{formatRate(topic.median_er)}</td>
                      <td className="px-2 py-2 text-end text-text-secondary">{formatRate(topic.mean_er)}</td>
                      <td className="px-2 py-2 text-start">
                        {topic.best_platform ? (
                          <span className="inline-flex items-center gap-1.5">
                            <PlatformMark
                              code={topic.best_platform}
                              platform={bestPlat}
                              size="sm"
                              className="size-4 border-0 bg-transparent"
                            />
                            <span>{platformName(bestPlat, topic.best_platform, locale)}</span>
                            <span className="text-caption-1-regular text-text-tertiary">
                              ({formatRate(topic.best_platform_median_er)})
                            </span>
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="py-2 ps-2 text-end whitespace-nowrap text-text-tertiary">
                        {formatDate(topic.last_published_at, locale)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 3b. Series Performance (>= 3 contents) */}
      <div className="flex flex-col gap-2 border-t border-separator-border pt-3">
        <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.series.heading")}</h3>
        <TopicSeriesCards series={data.series} platforms={platforms} />
      </div>

      {/* 3c. Variant Tags summary */}
      <div className="flex flex-col gap-2 border-t border-separator-border pt-3">
        <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.byTopic.tagsHeading")}</h3>
        {data.tags.length === 0 ? (
          <p className="rounded-xl bg-background-primary-default px-4 py-5 text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
            {t("historyAnalytics.byTopic.tagsEmpty")}
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
            <table className="w-full min-w-[540px] text-body-2-regular">
              <thead>
                <tr className="text-caption-1-medium text-text-tertiary">
                  <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.tag")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.count")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
                  <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.meanEr")}</th>
                  <th className="py-1.5 ps-2 text-start font-medium">{t("historyAnalytics.columns.platforms")}</th>
                </tr>
              </thead>
              <tbody>
                {data.tags.slice(0, 30).map((tag) => (
                  <tr key={tag.tag} className="border-t border-separator-border text-text-primary tabular-nums">
                    <td className="py-2 pe-3 font-medium">#{tag.tag}</td>
                    <td className="px-2 py-2 text-end">{tag.count.toLocaleString(locale)}</td>
                    <td className="px-2 py-2 text-end font-semibold">{formatRate(tag.median_er)}</td>
                    <td className="px-2 py-2 text-end text-text-secondary">{formatRate(tag.mean_er)}</td>
                    <td className="py-2 ps-2">
                      <div className="flex flex-wrap gap-1">
                        {tag.platforms.map((code) => (
                          <Chip key={code} variant="caption" color="soft">
                            {platformName(platforms.find((p) => p.code === code), code, locale)}
                          </Chip>
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Panel>
  );
}

// --- Dimension 4: By Format (summary + Platform × Format heatmap) --------------------------------

export function ByFormatSection({
  data,
  platforms,
}: {
  data: FormatDimensionOut;
  platforms: readonly Platform[];
}) {
  const { t, locale } = useI18n();

  const matrix = useMemo(() => {
    const cellMap = new Map<string, PlatformFormatCell>();
    let maxEr = 0;
    const codes: string[] = [];
    for (const cell of data.heatmap) {
      codes.push(cell.platform_code);
      cellMap.set(`${cell.platform_code}::${cell.format_code}`, cell);
      if (cell.median_er != null && cell.median_er > maxEr) maxEr = cell.median_er;
    }
    return {
      platformCodes: orderPlatforms(codes, platforms),
      cellMap,
      maxEr,
    };
  }, [data.heatmap, platforms]);

  return (
    <Panel title={t("historyAnalytics.byFormat.title")}>
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("historyAnalytics.byFormat.subtitle")}</p>

      {data.formats.length === 0 ? (
        <p className="rounded-xl bg-background-primary-default px-4 py-6 text-center text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("historyAnalytics.byFormat.empty")}
        </p>
      ) : (
        <div className="flex flex-col gap-4">
          {/* Format summary cards */}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {data.formats.map((item) => (
              <div
                key={item.format_code}
                className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3.5 shadow-xs dark:bg-background-tertiary-default"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-body-semibold text-text-primary">{t(FORMAT_LABELS[item.format_code])}</span>
                  {item.incomplete && (
                    <Chip variant="caption" color="yellow" title={t("historyAnalytics.incompleteHint")}>
                      {t("historyAnalytics.incomplete")}
                    </Chip>
                  )}
                </div>
                <dl className="grid grid-cols-2 gap-2 tabular-nums">
                  <div>
                    <dt className="text-caption-1-regular text-text-tertiary">{t("historyAnalytics.columns.medianEr")}</dt>
                    <dd className="text-title-3-semibold text-text-primary">{formatRate(item.median_er)}</dd>
                  </div>
                  <div>
                    <dt className="text-caption-1-regular text-text-tertiary">{t("historyAnalytics.columns.posts")}</dt>
                    <dd className="text-title-3-semibold text-text-primary">{item.posts.toLocaleString(locale)}</dd>
                  </div>
                </dl>
                <p className="text-caption-1-regular text-text-tertiary tabular-nums">
                  {t("historyAnalytics.byFormat.meanRef", { mean: formatRate(item.mean_er), erCount: item.posts_with_er })}
                </p>
              </div>
            ))}
          </div>

          {/* Platform × Format heatmap */}
          <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3.5 shadow-xs dark:bg-background-tertiary-default">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.byFormat.heatmapTitle")}</h3>
              <HeatmapLegend />
            </div>

            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] border-separate border-spacing-1.5 text-body-2-regular">
                <thead>
                  <tr className="text-caption-1-medium text-text-tertiary">
                    <th className="py-1 pe-2 text-start font-medium">{t("historyAnalytics.columns.platform")}</th>
                    {FORMAT_CODES.map((fmt) => (
                      <th key={fmt} className="px-2 py-1 text-center font-medium">
                        {t(FORMAT_LABELS[fmt])}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {matrix.platformCodes.map((code) => {
                    const plat = platforms.find((p) => p.code === code);
                    return (
                      <tr key={code}>
                        <th scope="row" className="py-1 pe-2 text-start font-medium text-text-primary">
                          <span className="inline-flex items-center gap-2">
                            <PlatformMark code={code} platform={plat} size="sm" />
                            <span>{platformName(plat, code, locale)}</span>
                          </span>
                        </th>
                        {FORMAT_CODES.map((fmt) => {
                          const cell = matrix.cellMap.get(`${code}::${fmt}`);
                          if (!cell) {
                            return (
                              <td
                                key={fmt}
                                className="rounded-lg bg-background-secondary-default px-3 py-2.5 text-center text-caption-1-regular text-text-tertiary"
                              >
                                —
                              </td>
                            );
                          }
                          const level = sequentialLevel(cell.median_er, matrix.maxEr);
                          return (
                            <td
                              key={fmt}
                              style={sequentialStyle(level)}
                              className="rounded-lg px-3 py-2 text-center tabular-nums"
                            >
                              <div className="flex flex-col items-center gap-0.5">
                                <span className="text-body-2-semibold">{formatRate(cell.median_er)}</span>
                                <span className="text-caption-1-regular opacity-85">
                                  {t("historyAnalytics.byFormat.cellPosts", { count: cell.posts })}
                                  {cell.incomplete ? " · *" : ""}
                                </span>
                              </div>
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="text-caption-1-regular text-text-tertiary">{t("historyAnalytics.byFormat.heatmapNote")}</p>
          </div>
        </div>
      )}
    </Panel>
  );
}

/** Shared sequential semantic-token legend bar (`--viz-seq-0` .. `--viz-seq-4`). */
export function HeatmapLegend({ className }: { className?: string }) {
  const { t } = useI18n();
  const levels = [0, 1, 2, 3, 4] as const;
  return (
    <div className={cx("flex items-center gap-1.5 text-caption-1-regular text-text-tertiary", className)}>
      <span>{t("historyAnalytics.heatmap.low")}</span>
      <span className="inline-flex items-center gap-0.5" aria-hidden>
        {levels.map((lv) => (
          <span
            key={lv}
            className="inline-block size-3.5 rounded-sm"
            style={{ backgroundColor: `var(--viz-seq-${lv})` }}
          />
        ))}
      </span>
      <span>{t("historyAnalytics.heatmap.high")}</span>
    </div>
  );
}
