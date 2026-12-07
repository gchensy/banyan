"use client";

import {
  RiBarChart2Line,
  RiDownload2Line,
  RiMagicLine,
} from "@remixicon/react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { apiDownload, errorMessage } from "@/lib/api";
import { formatDay, localDayKey } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  useAccounts,
  useHistoryAnalytics,
  usePlatforms,
  type PerformanceWindow,
  type TimeGranularity,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import {
  ByContentSection,
  ByFormatSection,
  ByPlatformSection,
  ByTopicSection,
} from "../analytics/history-dimensions";
import { ByTimeSection } from "../analytics/history-time-section";
import { WINDOW_LABEL } from "../analytics/numbers";
import { TopicSuggestionsModal } from "../ideas/topic-suggestions-modal";
import { appLink, navigate, NAVIGATE_EVENT } from "../link";
import { PageHeader, Panel } from "../page";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";
import { AnalyticsSubNav } from "./account-analytics";

const ALL_VALUE = "all";
const WINDOWS: readonly PerformanceWindow[] = ["d7", "d1", "d30", "latest"];
const PRESET_DAYS = ["all", "30", "90", "180", "365", "custom"] as const;
type RangeMode = (typeof PRESET_DAYS)[number];

const DIMENSION_TABS = ["all", "content", "platform", "topic", "format", "time"] as const;
type DimensionTab = (typeof DIMENSION_TABS)[number];

function readTabFromWindow(): DimensionTab {
  if (typeof window === "undefined") return "all";
  const raw = new URLSearchParams(window.location.search).get("tab");
  if (raw === "type") return "format";
  if (raw && (DIMENSION_TABS as readonly string[]).includes(raw)) {
    return raw as DimensionTab;
  }
  return "all";
}

/**
 * `/analytics/history`: 5-dimension history analytics (docs/06 §4, docs/10 §3).
 *
 * Fetches all 5 dimensions (`dimension=all`) with window/date/platform/account filters so switching
 * dimension tabs is instant, pauses queries on invalid custom date ranges, and supports CSV export
 * and rule-based topic suggestions.
 */
export function HistoryAnalyticsScreen() {
  const { t, locale } = useI18n();
  const notify = useNotice();
  const platforms = usePlatforms();
  const accounts = useAccounts();

  const today = useMemo(() => localDayKey(new Date()), []);
  const defaultSince = useMemo(() => {
    const d = new Date();
    d.setDate(d.getDate() - 89);
    return localDayKey(d);
  }, []);

  const [tab, setTabState] = useState<DimensionTab>(readTabFromWindow);
  const [windowKind, setWindowKind] = useState<PerformanceWindow>("d7");
  const [granularity, setGranularity] = useState<TimeGranularity>("week");
  const [rangeMode, setRangeMode] = useState<RangeMode>("all");
  const [since, setSince] = useState(defaultSince);
  const [until, setUntil] = useState(today);
  const [platform, setPlatform] = useState<string | null>(null);
  const [accountId, setAccountId] = useState<string | null>(null);
  const [suggestOpen, setSuggestOpen] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);

  const setTab = useCallback((next: DimensionTab) => {
    setTabState(next);
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    if (next === "all") params.delete("tab");
    else params.set("tab", next);
    const qs = params.toString();
    const href = `/analytics/history${qs ? `?${qs}` : ""}`;
    if (href !== window.location.pathname + window.location.search) {
      navigate(href, { replace: true });
    }
  }, []);

  useEffect(() => {
    function syncFromUrl() {
      if (window.location.pathname !== "/analytics/history") return;
      setTabState(readTabFromWindow());
    }
    window.addEventListener("popstate", syncFromUrl);
    window.addEventListener(NAVIGATE_EVENT, syncFromUrl);
    return () => {
      window.removeEventListener("popstate", syncFromUrl);
      window.removeEventListener(NAVIGATE_EVENT, syncFromUrl);
    };
  }, []);

  const candidateAccounts = useMemo(() => {
    const all = accounts.data ?? [];
    return platform ? all.filter((a) => a.platform_code === platform) : all;
  }, [accounts.data, platform]);

  const effectiveAccountId = useMemo(() => {
    if (!accountId) return null;
    return candidateAccounts.some((a) => a.id === accountId) ? accountId : null;
  }, [accountId, candidateAccounts]);

  const rangeError = useMemo(() => {
    if (rangeMode !== "custom") return null;
    if (!since || !until) return null;
    if (since > until) return t("accountAnalytics.filters.invalidRange");
    return null;
  }, [rangeMode, since, until, t]);

  // Pause queries on invalid custom date range, matching account-analytics.tsx.
  const customReady = rangeMode !== "custom" || (!rangeError && Boolean(since) && Boolean(until));

  const queryFilter = useMemo(
    () => ({
      dimension: "all" as const,
      window: windowKind,
      granularity,
      platform,
      account_id: effectiveAccountId,
      days: rangeMode === "all" || rangeMode === "custom" ? null : Number(rangeMode),
      since: rangeMode === "custom" ? since || null : null,
      until: rangeMode === "custom" ? until || null : null,
    }),
    [windowKind, granularity, platform, effectiveAccountId, rangeMode, since, until],
  );

  const history = useHistoryAnalytics(queryFilter, { enabled: customReady });

  const platformOptions = useMemo(
    () => [
      { id: ALL_VALUE, label: t("accountAnalytics.filters.allPlatforms") },
      ...(platforms.data ?? []).map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
    ],
    [platforms.data, locale, t],
  );

  const accountOptions = useMemo(
    () => [
      { id: ALL_VALUE, label: t("historyAnalytics.filters.allAccounts") },
      ...candidateAccounts.map((a) => ({
        id: a.id,
        label: `${a.display_name} (${platformName(platforms.data?.find((p) => p.code === a.platform_code), a.platform_code, locale)})`,
      })),
    ],
    [candidateAccounts, platforms.data, locale, t],
  );

  async function handleExportCsv() {
    setExportingCsv(true);
    try {
      await apiDownload("/analytics/export.csv", "banyan-posts.csv");
      notify(t("historyAnalytics.exportCsvDone"), "success");
    } catch (err) {
      notify(errorMessage(err, t), "info");
    } finally {
      setExportingCsv(false);
    }
  }

  const platformList = platforms.data ?? [];

  const headerActions = (
    <>
      <Button
        size="small"
        variant="secondary"
        leadingIcon={RiDownload2Line}
        disabled={exportingCsv}
        onClick={() => void handleExportCsv()}
      >
        {t("overview.exportCsv")}
      </Button>
      <Button size="small" leadingIcon={RiMagicLine} onClick={() => setSuggestOpen(true)}>
        {t("topicSuggestions.trigger")}
      </Button>
    </>
  );

  return (
    <>
      <PageHeader
        title={t("historyAnalytics.title")}
        subtitle={t("historyAnalytics.subtitle")}
        actions={headerActions}
      />

      <AnalyticsSubNav active="history" />

      <Panel>
        <div className="flex flex-wrap items-end gap-3">
          {/* Metric window selector (d7 default) */}
          <div className="flex flex-col gap-1">
            <span className="text-body-medium text-text-primary">{t("performance.window")}</span>
            <SegmentedControl
              aria-label={t("performance.window")}
              selectedKeys={[windowKind]}
              onSelectionChange={(keys) => {
                const [next] = [...keys];
                if (next) setWindowKind(next as PerformanceWindow);
              }}
            >
              {WINDOWS.map((w) => (
                <SegmentedControlItem key={w} id={w}>
                  {w === "latest" ? t("performance.latest") : t(WINDOW_LABEL[w])}
                </SegmentedControlItem>
              ))}
            </SegmentedControl>
          </div>

          {/* Date range selector */}
          <div className="flex flex-col gap-1">
            <span className="text-body-medium text-text-primary">{t("accountAnalytics.filters.range")}</span>
            <SegmentedControl
              aria-label={t("accountAnalytics.filters.range")}
              selectedKeys={[rangeMode]}
              onSelectionChange={(keys) => {
                const [next] = [...keys];
                if (next) setRangeMode(next as RangeMode);
              }}
            >
              <SegmentedControlItem id="all">{t("historyAnalytics.filters.allTime")}</SegmentedControlItem>
              <SegmentedControlItem id="30">{t("accountAnalytics.filters.days", { days: 30 })}</SegmentedControlItem>
              <SegmentedControlItem id="90">{t("accountAnalytics.filters.days", { days: 90 })}</SegmentedControlItem>
              <SegmentedControlItem id="180">{t("accountAnalytics.filters.days", { days: 180 })}</SegmentedControlItem>
              <SegmentedControlItem id="365">{t("accountAnalytics.filters.days", { days: 365 })}</SegmentedControlItem>
              <SegmentedControlItem id="custom">{t("accountAnalytics.filters.custom")}</SegmentedControlItem>
            </SegmentedControl>
          </div>

          <SelectField
            label={t("accountAnalytics.filters.platform")}
            size="sm"
            className="w-40"
            value={platform ?? ALL_VALUE}
            onChange={(next) => {
              setPlatform(next === ALL_VALUE ? null : next);
              setAccountId(null);
            }}
            options={platformOptions}
          />

          <SelectField
            label={t("historyAnalytics.filters.account")}
            size="sm"
            className="w-52"
            value={effectiveAccountId ?? ALL_VALUE}
            onChange={(next) => setAccountId(next === ALL_VALUE ? null : next)}
            options={accountOptions}
          />
        </div>

        {rangeMode === "custom" && (
          <div className="flex flex-wrap items-end gap-2">
            <Input
              size="small"
              type="date"
              label={t("accountAnalytics.filters.since")}
              value={since}
              isInvalid={Boolean(rangeError)}
              onChange={setSince}
            />
            <Input
              size="small"
              type="date"
              label={t("accountAnalytics.filters.until")}
              value={until}
              isInvalid={Boolean(rangeError)}
              onChange={setUntil}
            />
          </div>
        )}

        <FormError message={rangeError} />

        {/* Dimension focus selector */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-3">
          <SegmentedControl
            aria-label={t("historyAnalytics.tabs.aria")}
            selectedKeys={[tab]}
            onSelectionChange={(keys) => {
              const [next] = [...keys];
              if (next) setTab(next as DimensionTab);
            }}
          >
            {DIMENSION_TABS.map((dim) => (
              <SegmentedControlItem key={dim} id={dim}>
                {t(`historyAnalytics.tabs.${dim}`)}
              </SegmentedControlItem>
            ))}
          </SegmentedControl>

          {history.data && (
            <span className="text-caption-1-regular text-text-tertiary tabular-nums">
              {history.data.since && history.data.until
                ? t("historyAnalytics.summaryWithRange", {
                    posts: history.data.total_posts,
                    withEr: history.data.posts_with_er,
                    since: formatDay(history.data.since, locale),
                    until: formatDay(history.data.until, locale),
                    tz: history.data.timezone,
                  })
                : t("historyAnalytics.summaryAllTime", {
                    posts: history.data.total_posts,
                    withEr: history.data.posts_with_er,
                    tz: history.data.timezone,
                  })}
            </span>
          )}
        </div>
      </Panel>

      {(history.isPending && customReady) || platforms.isPending ? (
        <div className="flex flex-col gap-4">
          <Skeleton className="h-[260px]" />
          <Skeleton className="h-[300px]" />
          <Skeleton className="h-[260px]" />
        </div>
      ) : history.isError || platforms.isError ? (
        <ErrorState
          error={history.error ?? platforms.error}
          onRetry={() => {
            void history.refetch();
            void platforms.refetch();
          }}
        />
      ) : !history.data ? null : history.data.total_posts === 0 ? (
        <EmptyState
          icon={RiBarChart2Line}
          title={t("historyAnalytics.emptyTitle")}
          body={t("historyAnalytics.emptyBody")}
          action={
            <ButtonLink size="small" {...appLink("/publish")}>
              {t("historyAnalytics.goPublish")}
            </ButtonLink>
          }
        />
      ) : (
        <div className={cx("flex flex-col gap-4", (history.isPlaceholderData || !customReady) && "opacity-60")}>
          {(tab === "all" || tab === "content") && history.data.by_content && (
            <ByContentSection items={history.data.by_content} platforms={platformList} />
          )}

          {(tab === "all" || tab === "platform") && history.data.by_platform && (
            <ByPlatformSection items={history.data.by_platform} platforms={platformList} />
          )}

          {(tab === "all" || tab === "topic") && history.data.by_topic && (
            <ByTopicSection
              data={history.data.by_topic}
              platforms={platformList}
              onOpenSuggest={() => setSuggestOpen(true)}
            />
          )}

          {(tab === "all" || tab === "format") && history.data.by_format && (
            <ByFormatSection data={history.data.by_format} platforms={platformList} />
          )}

          {(tab === "all" || tab === "time") && history.data.by_time && (
            <ByTimeSection
              data={history.data.by_time}
              platforms={platformList}
              granularity={granularity}
              onGranularityChange={setGranularity}
            />
          )}
        </div>
      )}

      {suggestOpen && (
        <TopicSuggestionsModal isOpen showIdeasLink onClose={() => setSuggestOpen(false)} />
      )}
    </>
  );
}
