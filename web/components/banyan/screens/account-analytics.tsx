"use client";

import {
  RiBarChart2Line,
  RiFileChartLine,
  RiLineChartLine,
  RiUploadCloud2Line,
  RiUserAddLine,
  RiUserSmileLine,
} from "@remixicon/react";
import { useMemo, useState } from "react";

import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { formatDay, localDayKey } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  useAccounts,
  useAccountsAnalytics,
  usePlatforms,
  type AccountCard,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AccountSnapshotsModal } from "../accounts/account-snapshots-modal";
import {
  AccountAlertsPanel,
  AccountComparisonCardsPanel,
  WeeklyCadencePanel,
} from "../analytics/account-analytics-views";
import { GrowthCurveChart } from "../analytics/growth-curve-chart";
import { AppLink, appLink } from "../link";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const ALL_PLATFORMS = "all";
const PRESET_DAYS = [30, 90, 180, 365] as const;
type RangeMode = "30" | "90" | "180" | "365" | "custom";

function daysBetween(since: string, until: string): number {
  const [sy, sm, sd] = since.split("-").map(Number);
  const [ey, em, ed] = until.split("-").map(Number);
  return Math.round((Date.UTC(ey, em - 1, ed) - Date.UTC(sy, sm - 1, sd)) / 86_400_000);
}

/** Shared top tab bar connecting Account Growth, History Analytics, CSV Imports, and Weekly Reports. */
export function AnalyticsSubNav({ active }: { active: "accounts" | "history" | "imports" | "reports" }) {
  const { t } = useI18n();
  const tabClass = (isActive: boolean) =>
    cx(
      "inline-flex items-center gap-1.5 rounded-2lg px-3 py-1.5 text-body-2-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-border-focus-ring",
      isActive
        ? "bg-background-primary-default text-text-primary shadow-xs"
        : "text-text-secondary hover:bg-background-secondary-hover hover:text-text-primary",
    );
  return (
    <nav
      aria-label={t("accountAnalytics.tabs.navAria")}
      className="flex flex-wrap items-center gap-1.5 px-1"
    >
      <AppLink href="/analytics" aria-current={active === "accounts" ? "page" : undefined} className={tabClass(active === "accounts")}>
        <RiLineChartLine className="size-4" aria-hidden />
        {t("accountAnalytics.tabs.accounts")}
      </AppLink>
      <AppLink
        href="/analytics/history"
        aria-current={active === "history" ? "page" : undefined}
        className={tabClass(active === "history")}
      >
        <RiBarChart2Line className="size-4" aria-hidden />
        {t("accountAnalytics.tabs.history")}
      </AppLink>
      <AppLink
        href="/analytics/imports"
        aria-current={active === "imports" ? "page" : undefined}
        className={tabClass(active === "imports")}
      >
        <RiUploadCloud2Line className="size-4" aria-hidden />
        {t("accountAnalytics.tabs.imports")}
      </AppLink>
      <AppLink
        href="/reports"
        aria-current={active === "reports" ? "page" : undefined}
        className={tabClass(active === "reports")}
      >
        <RiFileChartLine className="size-4" aria-hidden />
        {t("accountAnalytics.tabs.reports")}
      </AppLink>
    </nav>
  );
}

/** `/analytics`: multi-account growth curves, platform comparison cards, weekly cadence, and anomaly alerts (docs/04 §6). */
export function AccountAnalyticsScreen() {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const accounts = useAccounts();

  const today = useMemo(() => localDayKey(new Date()), []);
  const defaultSince = useMemo(() => {
    const d = new Date();
    d.setDate(d.getDate() - 89);
    return localDayKey(d);
  }, []);

  const [platform, setPlatform] = useState<string | null>(null);
  const [rangeMode, setRangeMode] = useState<RangeMode>("90");
  const [since, setSince] = useState(defaultSince);
  const [until, setUntil] = useState(today);
  const [selectedAccountIds, setSelectedAccountIds] = useState<string[]>([]);
  const [backfillAccount, setBackfillAccount] = useState<Pick<AccountCard, "account_id" | "display_name"> | null>(
    null,
  );

  const candidateAccounts = useMemo(() => {
    const all = accounts.data ?? [];
    return platform ? all.filter((a) => a.platform_code === platform) : all;
  }, [accounts.data, platform]);

  const effectiveSelectedIds = useMemo(() => {
    const allowed = new Set(candidateAccounts.map((a) => a.id));
    return selectedAccountIds.filter((id) => allowed.has(id));
  }, [candidateAccounts, selectedAccountIds]);

  const rangeError = useMemo(() => {
    if (rangeMode !== "custom") return null;
    if (!since || !until) return null;
    if (since > until) return t("accountAnalytics.filters.invalidRange");
    if (daysBetween(since, until) > 366) return t("accountAnalytics.filters.rangeTooLarge");
    return null;
  }, [rangeMode, since, until, t]);

  const customReady = rangeMode !== "custom" || (!rangeError && Boolean(since) && Boolean(until));

  const queryFilter = useMemo(
    () => ({
      account_ids: effectiveSelectedIds.length > 0 ? effectiveSelectedIds : null,
      platform,
      days: rangeMode === "custom" ? undefined : Number(rangeMode),
      since: rangeMode === "custom" ? since || null : null,
      until: rangeMode === "custom" ? until || null : null,
    }),
    [effectiveSelectedIds, platform, rangeMode, since, until],
  );

  const analytics = useAccountsAnalytics(queryFilter, { enabled: customReady });

  const platformOptions = useMemo(
    () => [
      { id: ALL_PLATFORMS, label: t("accountAnalytics.filters.allPlatforms") },
      ...(platforms.data ?? []).map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
    ],
    [platforms.data, locale, t],
  );

  function toggleAccountChip(accountId: string) {
    setSelectedAccountIds((prev) =>
      prev.includes(accountId) ? prev.filter((id) => id !== accountId) : [...prev, accountId],
    );
  }

  const headerActions = (
    <>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiUserSmileLine} {...appLink("/accounts")}>
        {t("accountAnalytics.manageAccounts")}
      </ButtonLink>
      <ButtonLink size="small" leadingIcon={RiUploadCloud2Line} {...appLink("/analytics/imports")}>
        {t("accountAnalytics.importCsv")}
      </ButtonLink>
    </>
  );

  const platformList = platforms.data ?? [];

  return (
    <>
      <PageHeader
        title={t("accountAnalytics.title")}
        subtitle={t("accountAnalytics.subtitle")}
        actions={headerActions}
      />

      <AnalyticsSubNav active="accounts" />

      <Panel>
        <div className="flex flex-wrap items-end gap-3">
          <SelectField
            label={t("accountAnalytics.filters.platform")}
            size="sm"
            className="w-44"
            value={platform ?? ALL_PLATFORMS}
            onChange={(next) => {
              setPlatform(next === ALL_PLATFORMS ? null : next);
              setSelectedAccountIds([]);
            }}
            options={platformOptions}
          />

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
              {PRESET_DAYS.map((d) => (
                <SegmentedControlItem key={d} id={String(d)}>
                  {t("accountAnalytics.filters.days", { days: d })}
                </SegmentedControlItem>
              ))}
              <SegmentedControlItem id="custom">{t("accountAnalytics.filters.custom")}</SegmentedControlItem>
            </SegmentedControl>
          </div>

          {rangeMode === "custom" && (
            <div className="flex flex-wrap items-end gap-2">
              <Input
                size="small"
                type="date"
                label={t("accountAnalytics.filters.since")}
                value={since}
                onChange={setSince}
              />
              <Input
                size="small"
                type="date"
                label={t("accountAnalytics.filters.until")}
                value={until}
                onChange={setUntil}
              />
            </div>
          )}
        </div>

        <FormError message={rangeError} />

        {candidateAccounts.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5 border-t border-separator-border pt-3">
            <span className="me-1 text-caption-1-medium text-text-tertiary">
              {t("accountAnalytics.filters.accountsLabel")}
            </span>
            {candidateAccounts.map((acct) => {
              const selected =
                effectiveSelectedIds.length === 0 || effectiveSelectedIds.includes(acct.id);
              const explicit = effectiveSelectedIds.includes(acct.id);
              return (
                <button
                  key={acct.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => toggleAccountChip(acct.id)}
                  className={cx(
                    "inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-caption-1-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                    explicit
                      ? "border-accent-500 bg-status-blue-background text-status-blue-text"
                      : selected
                        ? "border-border-button-default bg-background-primary-default text-text-primary hover:bg-background-primary-hover"
                        : "border-separator-border bg-background-primary-default text-text-tertiary opacity-60 hover:opacity-100",
                  )}
                >
                  <PlatformMark
                    code={acct.platform_code}
                    platform={platformList.find((p) => p.code === acct.platform_code)}
                    size="sm"
                    className="size-4 border-0 bg-transparent"
                  />
                  <span className="max-w-[140px] truncate">{acct.display_name}</span>
                </button>
              );
            })}
            {effectiveSelectedIds.length > 0 && (
              <Button size="xs" variant="ghost" onClick={() => setSelectedAccountIds([])}>
                {t("accountAnalytics.filters.clearSelection")}
              </Button>
            )}
          </div>
        )}

        {analytics.data && (
          <p className="text-caption-1-regular text-text-tertiary">
            {t("accountAnalytics.filters.rangeLabel", {
              since: formatDay(analytics.data.since, locale),
              until: formatDay(analytics.data.until, locale),
              tz: analytics.data.timezone,
            })}
          </p>
        )}
      </Panel>

      {(analytics.isPending && customReady) || platforms.isPending ? (
        <div className="flex flex-col gap-4">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            <Skeleton className="h-[180px]" />
            <Skeleton className="h-[180px]" />
            <Skeleton className="h-[180px]" />
          </div>
          <Skeleton className="h-[340px]" />
        </div>
      ) : analytics.isError || platforms.isError ? (
        <ErrorState
          error={analytics.error ?? platforms.error}
          onRetry={() => {
            void analytics.refetch();
            void platforms.refetch();
          }}
        />
      ) : !analytics.data ? null : analytics.data.accounts.length === 0 ? (
        <EmptyState
          icon={RiUserAddLine}
          title={t("accountAnalytics.emptyTitle")}
          body={t("accountAnalytics.emptyBody")}
          action={
            <ButtonLink size="small" {...appLink("/accounts")}>
              {t("accountAnalytics.addAccount")}
            </ButtonLink>
          }
        />
      ) : (
        <div className={cx("flex flex-col gap-4", (analytics.isPlaceholderData || !customReady) && "opacity-60")}>
          {analytics.data.alerts.length > 0 && (
            <AccountAlertsPanel
              alerts={analytics.data.alerts}
              platforms={platformList}
              onBackfill={(accountId) => {
                const match = analytics.data.accounts.find((a) => a.card.account_id === accountId);
                if (match) setBackfillAccount(match.card);
              }}
            />
          )}

          <AccountComparisonCardsPanel
            items={analytics.data.accounts}
            platforms={platformList}
            onBackfill={(card) => setBackfillAccount(card)}
          />

          <GrowthCurveChart items={analytics.data.accounts} platforms={platformList} />

          <WeeklyCadencePanel items={analytics.data.accounts} platforms={platformList} />

          {analytics.data.alerts.length === 0 && (
            <AccountAlertsPanel alerts={analytics.data.alerts} platforms={platformList} />
          )}
        </div>
      )}

      {backfillAccount && (
        <AccountSnapshotsModal
          account={{ id: backfillAccount.account_id, display_name: backfillAccount.display_name }}
          onClose={() => setBackfillAccount(null)}
        />
      )}
    </>
  );
}
