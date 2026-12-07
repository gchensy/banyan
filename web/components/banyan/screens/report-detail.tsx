"use client";

import {
  RiAlertFill,
  RiArrowDownLine,
  RiArrowLeftLine,
  RiArrowUpLine,
  RiCalendarLine,
  RiCheckLine,
  RiCheckboxCircleLine,
  RiDownload2Line,
  RiErrorWarningLine,
  RiExternalLinkLine,
  RiFileCopyLine,
  RiRefreshLine,
  RiTrophyLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { api, apiDownload, errorMessage } from "@/lib/api";
import { formatDate, formatDateTime, formatDay } from "@/lib/format";
import type { Locale } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  usePlatforms,
  useReport,
  type Platform,
  type ReportDetail,
  type TargetState,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import {
  formatCount,
  formatRate,
  formatSignedCount,
  SOURCE_LABEL,
  WINDOW_LABEL,
} from "../analytics/numbers";
import { ScoreChip } from "../ideas/labels";
import { AppLink } from "../link";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { TARGET_STATE, TargetStateChip } from "../publish/labels";
import {
  parseReportData,
  type ReportAccountAlert,
  type ReportDueItem,
  type ReportHighlight,
} from "../reports/report-data";
import type { ScreenProps } from "../routes";
import { useNotice } from "../ui/notice";
import { ErrorState, Skeleton } from "../ui/states";

function describeReportAlert(
  alert: ReportAccountAlert,
  t: ReturnType<typeof useI18n>["t"],
  locale: Locale,
): string {
  const d = alert.details;
  if (alert.code === "follower_decline_7d") {
    const days = typeof d.consecutive_days === "number" ? d.consecutive_days : 7;
    const from = typeof d.from_date === "string" ? formatDay(d.from_date, locale) : "—";
    const to = typeof d.to_date === "string" ? formatDay(d.to_date, locale) : "—";
    const delta = typeof d.delta === "number" ? formatSignedCount(d.delta, locale) : "—";
    return `${t("accountAnalytics.alerts.follower_decline_7d.title", { days })} · ${t("accountAnalytics.alerts.follower_decline_7d.body", { from, to, delta })}`;
  }
  if (alert.code === "inactive_publish") {
    const days = typeof d.days_since_publish === "number" ? d.days_since_publish : 14;
    const last = typeof d.last_published_at === "string" ? formatDate(d.last_published_at, locale) : "—";
    return `${t("accountAnalytics.alerts.inactive_publish.title", { days })} · ${t("accountAnalytics.alerts.inactive_publish.body", { last })}`;
  }
  if (alert.code === "missing_snapshots") {
    const days = typeof d.days_missing === "number" ? d.days_missing : 7;
    const last = typeof d.last_snapshot_on === "string" ? formatDay(d.last_snapshot_on, locale) : null;
    const body = last
      ? t("accountAnalytics.alerts.missing_snapshots.bodyWithDate", { last })
      : t("accountAnalytics.alerts.missing_snapshots.bodyNever");
    return `${t("accountAnalytics.alerts.missing_snapshots.title", { days })} · ${body}`;
  }
  if (alert.code === "account_expired") return t("accounts.status.expired");
  if (alert.code === "account_expiring") return t("accounts.status.expiring");
  return alert.message;
}

/**
 * `/reports/[id]`: structured 5-section weekly report viewer + toggleable Markdown source +
 * authenticated `.md` download (docs/06 §6).
 */
export function ReportDetailScreen({ params }: ScreenProps) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const platforms = usePlatforms();
  const reportQuery = useReport(params.id ?? null);

  const [view, setView] = useState<"structured" | "markdown">("structured");
  const [downloading, setDownloading] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [copiedMd, setCopiedMd] = useState(false);

  const report = reportQuery.data ?? null;
  const parsed = useMemo(
    () => (report ? parseReportData(report.data, report.period_start, report.period_end) : null),
    [report],
  );

  async function handleDownload() {
    if (!report) return;
    setDownloading(true);
    try {
      await apiDownload(
        `/reports/${encodeURIComponent(report.id)}/markdown`,
        `banyan-report-${report.period_start}.md`,
      );
      notify(t("reports.downloadDone"), "success");
    } catch (err) {
      notify(errorMessage(err, t), "info");
    } finally {
      setDownloading(false);
    }
  }

  async function handleRegenerate() {
    if (!report) return;
    setRegenerating(true);
    try {
      const updated = await api<ReportDetail>("/reports/generate", {
        method: "POST",
        body: { period_start: report.period_start },
      });
      client.setQueryData(keys.report(updated.id), updated);
      void client.invalidateQueries({ queryKey: keys.reportsAll });
      notify(t("reports.detail.regeneratedNotice"), "success");
    } catch (err) {
      notify(errorMessage(err, t), "info");
    } finally {
      setRegenerating(false);
    }
  }

  async function handleCopyMarkdown() {
    if (!report) return;
    try {
      await navigator.clipboard.writeText(report.body_md);
      setCopiedMd(true);
      window.setTimeout(() => setCopiedMd(false), 2000);
    } catch {
      notify(t("errors.UNKNOWN"), "info");
    }
  }

  if (reportQuery.isPending) {
    return (
      <>
        <div className="px-1">
          <AppLink
            href="/reports"
            className="inline-flex items-center gap-1 text-body-2-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          >
            <RiArrowLeftLine className="size-4" aria-hidden />
            {t("reports.detail.backToList")}
          </AppLink>
        </div>
        <Skeleton className="h-[140px]" />
        <Skeleton className="h-[260px]" />
        <Skeleton className="h-[240px]" />
      </>
    );
  }

  if (reportQuery.isError || !report || !parsed) {
    return (
      <>
        <div className="px-1">
          <AppLink
            href="/reports"
            className="inline-flex items-center gap-1 text-body-2-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          >
            <RiArrowLeftLine className="size-4" aria-hidden />
            {t("reports.detail.backToList")}
          </AppLink>
        </div>
        <ErrorState error={reportQuery.error} onRetry={() => void reportQuery.refetch()} />
      </>
    );
  }

  const platformList = platforms.data ?? [];

  return (
    <>
      <div className="px-1">
        <AppLink
          href="/reports"
          className="inline-flex items-center gap-1 text-body-2-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
        >
          <RiArrowLeftLine className="size-4" aria-hidden />
          {t("reports.detail.backToList")}
        </AppLink>
      </div>

      <PageHeader
        title={t("reports.periodTitle", {
          start: formatDay(report.period_start, locale),
          end: formatDay(report.period_end, locale),
        })}
        subtitle={t("reports.detail.subtitle", {
          time: formatDateTime(report.created_at, locale),
          tz: parsed.timezone,
          published: parsed.summary.published_count,
        })}
        actions={
          <>
            <SegmentedControl
              aria-label={t("reports.detail.viewAria")}
              selectedKeys={[view]}
              onSelectionChange={(keys) => {
                const [next] = [...keys];
                if (next === "structured" || next === "markdown") setView(next);
              }}
            >
              <SegmentedControlItem id="structured">{t("reports.detail.structuredView")}</SegmentedControlItem>
              <SegmentedControlItem id="markdown">{t("reports.detail.markdownView")}</SegmentedControlItem>
            </SegmentedControl>
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiRefreshLine}
              disabled={regenerating}
              onClick={() => void handleRegenerate()}
            >
              {regenerating ? t("reports.detail.regenerating") : t("reports.detail.regenerate")}
            </Button>
            <Button
              size="small"
              leadingIcon={RiDownload2Line}
              disabled={downloading}
              onClick={() => void handleDownload()}
            >
              {downloading ? t("reports.downloading") : t("reports.downloadMd")}
            </Button>
          </>
        }
      />

      {view === "markdown" ? (
        <Panel
          title={
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>{t("reports.detail.markdownHeading")}</span>
              <Button
                size="xs"
                variant="secondary"
                leadingIcon={copiedMd ? RiCheckLine : RiFileCopyLine}
                onClick={() => void handleCopyMarkdown()}
              >
                {t(copiedMd ? "reports.detail.copied" : "reports.detail.copyMarkdown")}
              </Button>
            </div>
          }
        >
          <pre className="overflow-x-auto rounded-xl bg-background-primary-default p-4 font-mono text-caption-1-regular whitespace-pre-wrap break-words text-text-primary shadow-xs dark:bg-background-tertiary-default">
            {report.body_md}
          </pre>
        </Panel>
      ) : (
        <div className="flex flex-col gap-4">
          {/* Summary KPI strip */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <SummaryTile
              label={t("reports.detail.kpi.published")}
              value={parsed.summary.published_count.toLocaleString(locale)}
            />
            <SummaryTile
              label={t("reports.detail.kpi.platforms")}
              value={parsed.summary.platforms_count.toLocaleString(locale)}
            />
            <SummaryTile
              label={t("reports.detail.kpi.anomalies")}
              value={parsed.summary.anomalies_count.toLocaleString(locale)}
            />
            <SummaryTile
              label={t("reports.detail.kpi.nextWeek")}
              value={(
                parsed.summary.scheduled_ideas_count + parsed.summary.scheduled_targets_count
              ).toLocaleString(locale)}
            />
          </div>

          {/* 1. 本周发布 */}
          <Panel title={t("reports.sections.published")}>
            {parsed.published.length === 0 ? (
              <p className="text-body-2-regular text-text-tertiary">{t("reports.sections.publishedEmpty")}</p>
            ) : (
              <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
                <table className="w-full min-w-[700px] text-body-2-regular">
                  <thead>
                    <tr className="text-caption-1-medium text-text-tertiary">
                      <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.content")}</th>
                      <th className="px-2 py-1.5 text-start font-medium">{t("historyAnalytics.columns.platform")}</th>
                      <th className="px-2 py-1.5 text-end font-medium">{t("metrics.field.views")}</th>
                      <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.engagement")}</th>
                      <th className="py-1.5 ps-2 text-end font-medium">{t("performance.rate.er")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {parsed.published.map((item) => {
                      const plat = platformList.find((p) => p.code === item.platform_code);
                      return (
                        <tr key={item.target_id} className="border-t border-separator-border text-text-primary">
                          <td className="py-2 pe-3">
                            <div className="flex min-w-0 flex-col gap-0.5">
                              <div className="flex items-center gap-1.5">
                                <AppLink
                                  href={`/contents/${encodeURIComponent(item.content_id)}`}
                                  className="truncate font-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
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
                                {item.metrics?.partial && (
                                  <Chip variant="caption" color="yellow" title={t("historyAnalytics.incompleteHint")}>
                                    {t("historyAnalytics.incomplete")}
                                  </Chip>
                                )}
                              </div>
                              <span className="text-caption-1-regular text-text-tertiary">
                                {formatDateTime(item.published_at, locale)}
                              </span>
                            </div>
                          </td>
                          <td className="px-2 py-2">
                            <div className="flex items-center gap-2">
                              <PlatformMark code={item.platform_code} platform={plat} size="sm" />
                              <div className="flex min-w-0 flex-col">
                                <span>{platformName(plat, item.platform_code, locale)}</span>
                                <AppLink
                                  href={`/accounts/${encodeURIComponent(item.account_id)}`}
                                  className="truncate text-caption-1-regular text-text-tertiary outline-none hover:text-text-primary hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                                >
                                  {item.account_name}
                                </AppLink>
                              </div>
                            </div>
                          </td>
                          <td className="px-2 py-2 text-end tabular-nums">
                            {formatCount(item.metrics?.views, locale)}
                          </td>
                          <td className="px-2 py-2 text-end tabular-nums">
                            {formatCount(item.engagement, locale)}
                          </td>
                          <td className="py-2 ps-2 text-end tabular-nums">
                            {item.metrics ? (
                              <span className="font-semibold">{formatRate(item.metrics.er)}</span>
                            ) : (
                              <AppLink
                                href={`/publish/${encodeURIComponent(item.job_id)}?target=${encodeURIComponent(item.target_id)}`}
                                className="text-caption-1-medium text-text-secondary underline underline-offset-2 outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                              >
                                {t("overview.enterNumbers")}
                              </AppLink>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          {/* 2. 各平台数据 */}
          <Panel title={t("reports.sections.platforms")}>
            {parsed.platforms.length === 0 ? (
              <p className="text-body-2-regular text-text-tertiary">{t("reports.sections.platformsEmpty")}</p>
            ) : (
              <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
                <table className="w-full min-w-[600px] text-body-2-regular">
                  <thead>
                    <tr className="text-caption-1-medium text-text-tertiary">
                      <th className="py-1.5 pe-3 text-start font-medium">{t("historyAnalytics.columns.platform")}</th>
                      <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.posts")}</th>
                      <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.engagement")}</th>
                      <th className="px-2 py-1.5 text-end font-medium">{t("historyAnalytics.columns.medianEr")}</th>
                      <th className="py-1.5 ps-2 text-end font-medium">{t("reports.columns.followerGain")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {parsed.platforms.map((row) => {
                      const plat = platformList.find((p) => p.code === row.platform_code);
                      const gainTone =
                        row.follower_net_gain == null
                          ? "text-text-tertiary"
                          : row.follower_net_gain > 0
                            ? "text-status-lime-text"
                            : row.follower_net_gain < 0
                              ? "text-status-rose-text"
                              : "text-text-secondary";
                      return (
                        <tr key={row.platform_code} className="border-t border-separator-border text-text-primary tabular-nums">
                          <td className="py-2 pe-3">
                            <span className="inline-flex items-center gap-2 font-medium">
                              <PlatformMark code={row.platform_code} platform={plat} size="sm" />
                              {platformName(plat, row.platform_code, locale)}
                            </span>
                          </td>
                          <td className="px-2 py-2 text-end">{row.posts.toLocaleString(locale)}</td>
                          <td className="px-2 py-2 text-end">{formatCount(row.total_engagement, locale)}</td>
                          <td className="px-2 py-2 text-end font-semibold">{formatRate(row.median_er)}</td>
                          <td className="py-2 ps-2 text-end">
                            <span className="inline-flex items-center justify-end gap-1.5">
                              <span className={cx("font-medium", gainTone)}>
                                {formatSignedCount(row.follower_net_gain, locale)}
                              </span>
                              {row.followers_incomplete && (
                                <Chip variant="caption" color="yellow" title={t("reports.columns.followersIncomplete")}>
                                  {t("historyAnalytics.incomplete")}
                                </Chip>
                              )}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          {/* 3. 表现最好 / 最差 */}
          <Panel title={t("reports.sections.highlights")}>
            {!parsed.highlights.best && !parsed.highlights.worst ? (
              <p className="text-body-2-regular text-text-tertiary">{t("reports.sections.highlightsEmpty")}</p>
            ) : (
              <div className="grid gap-3 lg:grid-cols-2">
                {parsed.highlights.best && (
                  <HighlightCard
                    kind="best"
                    highlight={parsed.highlights.best}
                    platforms={platformList}
                    locale={locale}
                  />
                )}
                {parsed.highlights.worst && (
                  <HighlightCard
                    kind="worst"
                    highlight={parsed.highlights.worst}
                    platforms={platformList}
                    locale={locale}
                  />
                )}
              </div>
            )}
          </Panel>

          {/* 4. 观察 */}
          <Panel title={t("reports.sections.observations")}>
            <div className="flex flex-col gap-4">
              {/* 4a. Pending collections */}
              <div className="flex flex-col gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-body-semibold text-text-primary">{t("reports.observations.pendingHeading")}</h3>
                  <Chip variant="caption" color="blue">
                    {t("overview.metricsDue", { count: parsed.observations.metrics_due_count })}
                  </Chip>
                  <Chip variant="caption" color="soft">
                    {t("overview.metricsMissed", { count: parsed.observations.metrics_missed_count })}
                  </Chip>
                </div>
                {(parsed.observations.metrics_due.length > 0 || parsed.observations.metrics_missed.length > 0) && (
                  <div className="grid gap-2 md:grid-cols-2">
                    <DueList
                      heading={t("overview.todo.metrics_due")}
                      items={parsed.observations.metrics_due}
                      platforms={platformList}
                      missed={false}
                      locale={locale}
                    />
                    <DueList
                      heading={t("overview.todo.metrics_missed")}
                      items={parsed.observations.metrics_missed}
                      platforms={platformList}
                      missed
                      locale={locale}
                    />
                  </div>
                )}
              </div>

              {/* 4b. 3x / 0.3x ER anomalies */}
              <div className="flex flex-col gap-2 border-t border-separator-border pt-3">
                <div className="flex items-center gap-2">
                  <h3 className="text-body-semibold text-text-primary">{t("historyAnalytics.anomalies.title")}</h3>
                  <Chip variant="caption" color={parsed.observations.er_anomalies.length > 0 ? "yellow" : "soft"}>
                    {parsed.observations.er_anomalies.length}
                  </Chip>
                </div>
                {parsed.observations.er_anomalies.length === 0 ? (
                  <p className="text-body-2-regular text-text-tertiary">{t("reports.observations.anomaliesEmpty")}</p>
                ) : (
                  <ul className="flex flex-col gap-2">
                    {parsed.observations.er_anomalies.map((anomaly) => {
                      const plat = platformList.find((p) => p.code === anomaly.platform_code);
                      const high = anomaly.kind === "high";
                      return (
                        <li
                          key={anomaly.target_id}
                          className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-background-primary-default px-3.5 py-2.5 shadow-xs dark:bg-background-tertiary-default"
                        >
                          <div className="flex min-w-0 flex-1 items-center gap-2">
                            <Chip variant="caption" color={high ? "lime" : "rose"} className="gap-0.5">
                              {high ? (
                                <RiArrowUpLine className="size-3" aria-hidden />
                              ) : (
                                <RiArrowDownLine className="size-3" aria-hidden />
                              )}
                              {t(high ? "historyAnalytics.anomalies.high" : "historyAnalytics.anomalies.low")}
                            </Chip>
                            <AppLink
                              href={`/contents/${encodeURIComponent(anomaly.content_id)}`}
                              className="truncate text-body-2-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                            >
                              {anomaly.content_title || t("contents.untitled")}
                            </AppLink>
                            <span className="text-caption-1-regular text-text-tertiary">
                              {platformName(plat, anomaly.platform_code, locale)} ·{" "}
                              {anomaly.account_id ? (
                                <AppLink
                                  href={`/accounts/${encodeURIComponent(anomaly.account_id)}`}
                                  className="outline-none hover:text-text-primary hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                                >
                                  {anomaly.account_name}
                                </AppLink>
                              ) : (
                                anomaly.account_name
                              )}
                            </span>
                          </div>
                          <div className="flex shrink-0 flex-wrap items-center gap-2 text-caption-1-regular tabular-nums">
                            <span className="font-semibold text-text-primary">{formatRate(anomaly.er)}</span>
                            <Chip variant="caption" color={high ? "lime" : "rose"}>
                              {anomaly.ratio.toFixed(2)}×
                            </Chip>
                            <span className="text-text-tertiary">
                              {t("historyAnalytics.anomalies.baseline", {
                                baseline: formatRate(anomaly.baseline_median_er),
                                samples: anomaly.baseline_sample_size,
                              })}{" "}
                              · {t(WINDOW_LABEL[anomaly.window_kind])} / {t(SOURCE_LABEL[anomaly.source])}
                            </span>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>

              {/* 4c. Account alerts */}
              <div className="flex flex-col gap-2 border-t border-separator-border pt-3">
                <div className="flex items-center gap-2">
                  <h3 className="text-body-semibold text-text-primary">{t("reports.observations.alertsHeading")}</h3>
                  {parsed.observations.account_alerts.length > 0 && (
                    <Chip variant="caption" color="rose">
                      {parsed.observations.account_alerts.length}
                    </Chip>
                  )}
                </div>
                {parsed.observations.account_alerts.length === 0 ? (
                  <p className="flex items-center gap-2 text-body-2-regular text-text-secondary">
                    <RiCheckboxCircleLine className="size-4 text-status-lime-text" aria-hidden />
                    {t("reports.observations.alertsEmpty")}
                  </p>
                ) : (
                  <ul className="flex flex-col gap-2">
                    {parsed.observations.account_alerts.map((alert, idx) => {
                      const plat = platformList.find((p) => p.code === alert.platform_code);
                      const critical = alert.severity === "critical";
                      return (
                        <li
                          key={`${alert.account_id}-${alert.code}-${idx}`}
                          className={cx(
                            "flex flex-wrap items-start justify-between gap-2 rounded-xl px-3.5 py-2.5",
                            critical
                              ? "bg-status-rose-background text-status-rose-text"
                              : "bg-status-yellow-background text-status-yellow-text",
                          )}
                        >
                          <div className="flex min-w-0 flex-1 items-start gap-2">
                            <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
                            <div className="flex min-w-0 flex-col gap-0.5">
                              <span className="text-body-2-semibold">
                                {alert.display_name} ({platformName(plat, alert.platform_code, locale)})
                              </span>
                              <span className="text-caption-1-regular opacity-90">
                                {describeReportAlert(alert, t, locale)}
                              </span>
                            </div>
                          </div>
                          <AppLink
                            href={`/accounts/${encodeURIComponent(alert.account_id)}`}
                            className="text-caption-1-medium underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                          >
                            {t("accountAnalytics.alerts.viewAccount")}
                          </AppLink>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>
          </Panel>

          {/* 5. 下周计划 */}
          <Panel
            title={t("reports.sections.nextWeekPlan", {
              start: parsed.next_week_plan.period_start
                ? formatDay(parsed.next_week_plan.period_start, locale)
                : "—",
              end: parsed.next_week_plan.period_end
                ? formatDay(parsed.next_week_plan.period_end, locale)
                : "—",
            })}
          >
            {parsed.next_week_plan.scheduled_ideas.length === 0 &&
            parsed.next_week_plan.scheduled_targets.length === 0 ? (
              <p className="text-body-2-regular text-text-tertiary">{t("reports.sections.nextWeekEmpty")}</p>
            ) : (
              <div className="grid gap-4 lg:grid-cols-2">
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-body-semibold text-text-primary">{t("reports.plan.ideasHeading")}</h3>
                    <AppLink
                      href="/ideas"
                      className="text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    >
                      {t("overview.allIdeas")}
                    </AppLink>
                  </div>
                  {parsed.next_week_plan.scheduled_ideas.length === 0 ? (
                    <p className="text-caption-1-regular text-text-tertiary">{t("reports.plan.ideasEmpty")}</p>
                  ) : (
                    <ul className="flex flex-col gap-2">
                      {parsed.next_week_plan.scheduled_ideas.map((idea) => (
                        <li
                          key={idea.id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-background-primary-default px-3 py-2.5 shadow-xs dark:bg-background-tertiary-default"
                        >
                          <div className="flex min-w-0 flex-1 flex-col gap-1">
                            <AppLink
                              href="/ideas"
                              className="truncate text-body-2-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                            >
                              {idea.title}
                            </AppLink>
                            <div className="flex flex-wrap items-center gap-1.5 text-caption-1-regular text-text-tertiary">
                              <span className="inline-flex items-center gap-1">
                                <RiCalendarLine className="size-3.5" aria-hidden />
                                {idea.scheduled_for
                                  ? formatDay(idea.scheduled_for, locale)
                                  : t("reports.plan.dateTbd")}
                              </span>
                              {idea.topics.map((topic) => (
                                <Chip key={topic} variant="caption" color="soft" className="py-0">
                                  #{topic}
                                </Chip>
                              ))}
                            </div>
                          </div>
                          <ScoreChip score={idea.score} />
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-body-semibold text-text-primary">{t("reports.plan.targetsHeading")}</h3>
                    <AppLink
                      href="/calendar"
                      className="text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    >
                      {t("nav.calendar")}
                    </AppLink>
                  </div>
                  {parsed.next_week_plan.scheduled_targets.length === 0 ? (
                    <p className="text-caption-1-regular text-text-tertiary">{t("reports.plan.targetsEmpty")}</p>
                  ) : (
                    <ul className="flex flex-col gap-2">
                      {parsed.next_week_plan.scheduled_targets.map((target) => {
                        const plat = platformList.find((p) => p.code === target.platform_code);
                        return (
                          <li
                            key={target.target_id}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-background-primary-default px-3 py-2.5 shadow-xs dark:bg-background-tertiary-default"
                          >
                            <div className="flex min-w-0 flex-1 items-center gap-2">
                              <PlatformMark code={target.platform_code} platform={plat} size="sm" />
                              <div className="flex min-w-0 flex-col">
                                <AppLink
                                  href={`/contents/${encodeURIComponent(target.content_id)}`}
                                  className="truncate text-body-2-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                                >
                                  {target.content_title || t("contents.untitled")}
                                </AppLink>
                                <span className="truncate text-caption-1-regular text-text-tertiary">
                                  {platformName(plat, target.platform_code, locale)} · {target.account_name}
                                  {target.scheduled_at ? ` · ${formatDateTime(target.scheduled_at, locale)}` : ""}
                                </span>
                              </div>
                            </div>
                            <div className="flex shrink-0 items-center gap-2">
                              {target.state in TARGET_STATE && (
                                <TargetStateChip state={target.state as TargetState} />
                              )}
                              <AppLink
                                href={`/publish/${encodeURIComponent(target.job_id)}?target=${encodeURIComponent(target.target_id)}`}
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
              </div>
            )}
          </Panel>
        </div>
      )}
    </>
  );
}

function SummaryTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-2xl bg-background-secondary-default p-4">
      <span className="text-caption-1-medium text-text-tertiary">{label}</span>
      <span className="text-title-2-semibold text-text-primary tabular-nums">{value}</span>
    </div>
  );
}

function HighlightCard({
  kind,
  highlight,
  platforms,
  locale,
}: {
  kind: "best" | "worst";
  highlight: ReportHighlight;
  platforms: readonly Platform[];
  locale: Locale;
}) {
  const { t } = useI18n();
  const plat = platforms.find((p) => p.code === highlight.platform_code);
  const isBest = kind === "best";
  return (
    <article className="flex flex-col gap-3 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-tertiary-default">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Chip variant="caption" color={isBest ? "lime" : "yellow"} className="gap-1">
          {isBest ? <RiTrophyLine className="size-3.5" aria-hidden /> : <RiErrorWarningLine className="size-3.5" aria-hidden />}
          {t(isBest ? "reports.highlights.best" : "reports.highlights.worst")}
        </Chip>
        <span className="text-headline-semibold text-text-primary tabular-nums">{formatRate(highlight.er)}</span>
      </div>

      <div className="flex items-start gap-2.5">
        <PlatformMark code={highlight.platform_code} platform={plat} size="sm" className="mt-0.5" />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex items-center gap-1.5">
            <AppLink
              href={`/contents/${encodeURIComponent(highlight.content_id)}`}
              className="truncate text-body-semibold text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
            >
              {highlight.content_title || t("contents.untitled")}
            </AppLink>
            {highlight.post_url && (
              <a
                href={highlight.post_url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={t("publish.target.openPost")}
                className="text-foreground-icon-tertiary hover:text-text-primary"
              >
                <RiExternalLinkLine className="size-3.5" aria-hidden />
              </a>
            )}
          </div>
          <span className="text-caption-1-regular text-text-tertiary">
            {platformName(plat, highlight.platform_code, locale)} · {highlight.account_name} ·{" "}
            {formatDate(highlight.published_at, locale)}
          </span>
        </div>
      </div>

      <dl className="grid grid-cols-3 gap-2 rounded-xl bg-background-secondary-default p-2.5 text-caption-1-regular tabular-nums sm:grid-cols-5">
        <div>
          <dt className="text-text-tertiary">{t("metrics.field.views")}</dt>
          <dd className="font-medium text-text-primary">{formatCount(highlight.views, locale)}</dd>
        </div>
        <div>
          <dt className="text-text-tertiary">{t("metrics.field.likes")}</dt>
          <dd className="font-medium text-text-primary">{formatCount(highlight.likes, locale)}</dd>
        </div>
        <div>
          <dt className="text-text-tertiary">{t("metrics.field.comments")}</dt>
          <dd className="font-medium text-text-primary">{formatCount(highlight.comments, locale)}</dd>
        </div>
        <div>
          <dt className="text-text-tertiary">{t("metrics.field.shares")}</dt>
          <dd className="font-medium text-text-primary">{formatCount(highlight.shares, locale)}</dd>
        </div>
        <div>
          <dt className="text-text-tertiary">{t("metrics.field.saves")}</dt>
          <dd className="font-medium text-text-primary">{formatCount(highlight.saves, locale)}</dd>
        </div>
      </dl>

      {highlight.reasons.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="text-caption-1-semibold text-text-secondary">{t("reports.highlights.reasons")}</span>
          <ul className="list-disc space-y-1 ps-4 text-caption-1-regular text-text-secondary">
            {highlight.reasons.map((reason, idx) => (
              <li key={idx}>{reason}</li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}

function DueList({
  heading,
  items,
  platforms,
  missed,
  locale,
}: {
  heading: string;
  items: readonly ReportDueItem[];
  platforms: readonly Platform[];
  missed: boolean;
  locale: Locale;
}) {
  const { t } = useI18n();
  if (items.length === 0) return null;
  return (
    <div className="flex flex-col gap-1.5 rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
      <span className="text-caption-1-semibold text-text-secondary">{heading}</span>
      <ul className="flex flex-col gap-1.5">
        {items.map((item) => {
          const plat = platforms.find((p) => p.code === item.platform_code);
          return (
            <li key={`${item.target_id}-${item.window_kind}`} className="flex items-center justify-between gap-2 text-caption-1-regular">
              <AppLink
                href={`/contents/${encodeURIComponent(item.content_id)}`}
                className="min-w-0 truncate font-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              >
                {item.content_title || t("contents.untitled")}
              </AppLink>
              <span className="shrink-0 text-text-tertiary">
                {platformName(plat, item.platform_code, locale)} · {t(WINDOW_LABEL[item.window_kind])} ·{" "}
                {missed
                  ? t("overview.todo.closedAt", { time: formatDateTime(item.closes_at, locale) })
                  : t("overview.todo.closesAt", { time: formatDateTime(item.closes_at, locale) })}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
