"use client";

import {
  RiAddLine,
  RiAlertLine,
  RiArrowRightSLine,
  RiDownload2Line,
  RiFileChartLine,
  RiTrophyLine,
} from "@remixicon/react";
import { useMemo, useRef, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { apiDownload, errorMessage } from "@/lib/api";
import { formatDateTime, formatDay } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { platformName, usePlatforms, useReports, type ReportListItem } from "@/lib/queries";
import { cx } from "@/utils/cx";
import { directionalIconClass } from "@/utils/directional-icon";

import { formatRate } from "../analytics/numbers";
import { AppLink } from "../link";
import { PageHeader, Panel } from "../page";
import { GenerateReportModal } from "../reports/generate-report-modal";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";
import { AnalyticsSubNav } from "./account-analytics";

const PAGE_SIZE = 20;

/**
 * `/reports`: paginated weekly reports list with manual generation trigger and authenticated
 * Markdown download (docs/06 §6, docs/10 §3).
 */
export function ReportsScreen() {
  const { t, locale } = useI18n();
  const notify = useNotice();
  const platforms = usePlatforms();
  const listRef = useRef<HTMLDivElement>(null);

  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [page, setPage] = useState(1);
  const [generateOpen, setGenerateOpen] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const rangeInvalid = Boolean(since && until && since > until);

  const filter = useMemo(
    () => ({
      since: since || null,
      until: until || null,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    }),
    [since, until, page],
  );

  const reports = useReports(filter, { enabled: !rangeInvalid });

  async function handleDownload(item: ReportListItem) {
    setDownloadingId(item.id);
    try {
      await apiDownload(
        `/reports/${encodeURIComponent(item.id)}/markdown`,
        `banyan-report-${item.period_start}.md`,
      );
      notify(t("reports.downloadDone"), "success");
    } catch (err) {
      notify(errorMessage(err, t), "info");
    } finally {
      setDownloadingId(null);
    }
  }

  const hasFilter = Boolean(since || until);
  const platformList = platforms.data ?? [];

  return (
    <>
      <PageHeader
        title={t("reports.title")}
        subtitle={t("reports.subtitle")}
        actions={
          <Button size="small" leadingIcon={RiAddLine} onClick={() => setGenerateOpen(true)}>
            {t("reports.generate.button")}
          </Button>
        }
      />

      <AnalyticsSubNav active="reports" />

      <Panel>
        <div className="flex flex-wrap items-end gap-3">
          <Input
            size="small"
            type="date"
            label={t("reports.filters.since")}
            value={since}
            isInvalid={rangeInvalid}
            onChange={(value) => {
              setSince(value);
              setPage(1);
            }}
          />
          <Input
            size="small"
            type="date"
            label={t("reports.filters.until")}
            value={until}
            isInvalid={rangeInvalid}
            onChange={(value) => {
              setUntil(value);
              setPage(1);
            }}
          />
          {hasFilter && (
            <Button
              size="small"
              variant="ghost"
              onClick={() => {
                setSince("");
                setUntil("");
                setPage(1);
              }}
            >
              {t("materials.clearFilters")}
            </Button>
          )}
        </div>
        <FormError message={rangeInvalid ? t("accountAnalytics.filters.invalidRange") : null} />
      </Panel>

      {rangeInvalid ? null : reports.isPending ? (
        <div className="flex flex-col gap-3">
          <Skeleton className="h-[112px]" />
          <Skeleton className="h-[112px]" />
          <Skeleton className="h-[112px]" />
        </div>
      ) : reports.isError ? (
        <ErrorState error={reports.error} onRetry={() => void reports.refetch()} />
      ) : reports.data.items.length === 0 ? (
        <EmptyState
          icon={RiFileChartLine}
          title={hasFilter ? t("reports.noMatchTitle") : t("reports.emptyTitle")}
          body={hasFilter ? t("reports.noMatchBody") : t("reports.emptyBody")}
          action={
            hasFilter ? (
              <Button
                size="small"
                variant="secondary"
                onClick={() => {
                  setSince("");
                  setUntil("");
                  setPage(1);
                }}
              >
                {t("materials.clearFilters")}
              </Button>
            ) : (
              <Button size="small" leadingIcon={RiAddLine} onClick={() => setGenerateOpen(true)}>
                {t("reports.generate.first")}
              </Button>
            )
          }
        />
      ) : (
        <div ref={listRef} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("reports.count", { count: reports.data.total })}
          </span>

          <ul className={cx("flex flex-col gap-3", reports.isPlaceholderData && "opacity-60 transition-opacity")}>
            {reports.data.items.map((item) => {
              const s = item.summary;
              const bestPlat = s.best_platform
                ? platformName(
                    platformList.find((p) => p.code === s.best_platform),
                    s.best_platform,
                    locale,
                  )
                : null;
              const pendingCollections = s.metrics_due_count + s.metrics_missed_count;
              return (
                <li
                  key={item.id}
                  className="flex flex-wrap items-start justify-between gap-4 rounded-2xl bg-background-secondary-default p-4 transition-colors hover:bg-background-secondary-hover"
                >
                  <div className="flex min-w-0 flex-1 flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <AppLink
                        href={`/reports/${encodeURIComponent(item.id)}`}
                        className="text-headline-semibold text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                      >
                        {t("reports.periodTitle", {
                          start: formatDay(item.period_start, locale),
                          end: formatDay(item.period_end, locale),
                        })}
                      </AppLink>
                      <span className="text-caption-1-regular text-text-tertiary">
                        {t("reports.generatedAt", { time: formatDateTime(item.created_at, locale) })}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 tabular-nums">
                      <Chip variant="caption" color="soft">
                        {t("reports.summary.published", { count: s.published_count })}
                      </Chip>
                      <Chip variant="caption" color="soft">
                        {t("reports.summary.platforms", { count: s.platforms_count })}
                      </Chip>
                      {s.anomalies_count > 0 && (
                        <Chip variant="caption" color="yellow" className="gap-1">
                          <RiAlertLine className="size-3" aria-hidden />
                          {t("reports.summary.anomalies", { count: s.anomalies_count })}
                        </Chip>
                      )}
                      {pendingCollections > 0 && (
                        <Chip variant="caption" color="blue">
                          {t("reports.summary.pendingMetrics", { count: pendingCollections })}
                        </Chip>
                      )}
                      {s.account_alerts_count > 0 && (
                        <Chip variant="caption" color="rose">
                          {t("reports.summary.accountAlerts", { count: s.account_alerts_count })}
                        </Chip>
                      )}
                      {(s.scheduled_ideas_count > 0 || s.scheduled_targets_count > 0) && (
                        <Chip variant="caption" color="soft">
                          {t("reports.summary.nextWeek", {
                            ideas: s.scheduled_ideas_count,
                            targets: s.scheduled_targets_count,
                          })}
                        </Chip>
                      )}
                    </div>

                    {s.best_content_title && (
                      <p className="flex flex-wrap items-center gap-1.5 text-caption-1-regular text-text-secondary">
                        <RiTrophyLine className="size-3.5 shrink-0 text-status-lime-text" aria-hidden />
                        <span className="truncate font-medium text-text-primary">{s.best_content_title}</span>
                        {bestPlat && <span>· {bestPlat}</span>}
                        <span className="tabular-nums">· {formatRate(s.best_er)}</span>
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    <Button
                      size="xs"
                      variant="secondary"
                      leadingIcon={RiDownload2Line}
                      disabled={downloadingId === item.id}
                      onClick={() => void handleDownload(item)}
                    >
                      {downloadingId === item.id ? t("reports.downloading") : t("reports.downloadMdShort")}
                    </Button>
                    <AppLink
                      href={`/reports/${encodeURIComponent(item.id)}`}
                      className="inline-flex h-7 items-center gap-1 rounded-lg bg-background-primary-default px-2.5 text-caption-1-medium text-text-primary shadow-xs outline-none hover:bg-background-primary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    >
                      {t("reports.openReport")}
                      <RiArrowRightSLine
                        className={cx("size-4 text-foreground-icon-secondary", directionalIconClass(RiArrowRightSLine))}
                        aria-hidden
                      />
                    </AppLink>
                  </div>
                </li>
              );
            })}
          </ul>

          {reports.data.total > PAGE_SIZE && (
            <Pagination
              page={page}
              totalPages={Math.ceil(reports.data.total / PAGE_SIZE)}
              onChange={(next) => {
                setPage(next);
                listRef.current?.scrollIntoView({ block: "start", behavior: "smooth" });
              }}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="justify-center"
            />
          )}
        </div>
      )}

      {generateOpen && <GenerateReportModal isOpen onClose={() => setGenerateOpen(false)} />}
    </>
  );
}
