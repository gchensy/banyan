"use client";

import {
  RiAlertFill,
  RiArrowRightUpLine,
  RiCalendarCheckLine,
  RiCheckboxCircleLine,
  RiEditLine,
  RiErrorWarningLine,
} from "@remixicon/react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { formatDate, formatDay } from "@/lib/format";
import type { Locale, MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  type AccountAlert,
  type AccountAnalyticsItem,
  type AccountCard,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AppLink } from "../link";
import { Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { formatCount, formatRate, formatSignedCount, formatSignedRate, SOURCE_LABEL } from "./numbers";

const ACCOUNT_STATUS_CHIP: Record<string, { label: MessageKey; color: "lime" | "yellow" | "rose" | "neutral" }> = {
  active: { label: "accounts.status.active", color: "lime" },
  expiring: { label: "accounts.status.expiring", color: "yellow" },
  expired: { label: "accounts.status.expired", color: "rose" },
  disabled: { label: "accounts.status.disabled", color: "neutral" },
};

function describeAlert(
  alert: AccountAlert,
  t: ReturnType<typeof useI18n>["t"],
  locale: Locale,
): { title: string; body: string } {
  const details = alert.details ?? {};
  if (alert.code === "follower_decline_7d") {
    const days = typeof details.consecutive_days === "number" ? details.consecutive_days : 7;
    const from = typeof details.from_date === "string" ? formatDay(details.from_date, locale) : "—";
    const to = typeof details.to_date === "string" ? formatDay(details.to_date, locale) : "—";
    const delta = typeof details.delta === "number" ? formatSignedCount(details.delta, locale) : "—";
    return {
      title: t("accountAnalytics.alerts.follower_decline_7d.title", { days }),
      body: t("accountAnalytics.alerts.follower_decline_7d.body", { from, to, delta }),
    };
  }
  if (alert.code === "inactive_publish") {
    const days = typeof details.days_since_publish === "number" ? details.days_since_publish : 14;
    const last = typeof details.last_published_at === "string" ? formatDate(details.last_published_at, locale) : "—";
    return {
      title: t("accountAnalytics.alerts.inactive_publish.title", { days }),
      body: t("accountAnalytics.alerts.inactive_publish.body", { last }),
    };
  }
  if (alert.code === "missing_snapshots") {
    const days = typeof details.days_missing === "number" ? details.days_missing : 7;
    const last = typeof details.last_snapshot_on === "string" ? formatDay(details.last_snapshot_on, locale) : null;
    return {
      title: t("accountAnalytics.alerts.missing_snapshots.title", { days }),
      body: last
        ? t("accountAnalytics.alerts.missing_snapshots.bodyWithDate", { last })
        : t("accountAnalytics.alerts.missing_snapshots.bodyNever"),
    };
  }
  return { title: alert.code, body: alert.message };
}

/** Rule-based anomaly alerts banner/panel (`follower_decline_7d`, `inactive_publish`, `missing_snapshots`). */
export function AccountAlertsPanel({
  alerts,
  platforms,
  onBackfill,
  hideAccountLink = false,
}: {
  alerts: readonly AccountAlert[];
  platforms: readonly Platform[];
  onBackfill?: (accountId: string) => void;
  hideAccountLink?: boolean;
}) {
  const { t, locale } = useI18n();
  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          {t("accountAnalytics.alerts.title")}
          {alerts.length > 0 && (
            <Chip variant="caption" color="yellow">
              {t("accountAnalytics.alerts.count", { count: alerts.length })}
            </Chip>
          )}
        </span>
      }
    >
      {alerts.length === 0 ? (
        <p className="flex items-center gap-2 text-body-2-regular text-text-secondary">
          <RiCheckboxCircleLine className="size-4 shrink-0 text-status-lime-text" aria-hidden />
          {t("accountAnalytics.alerts.none")}
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {alerts.map((alert) => {
            const platform = platforms.find((p) => p.code === alert.platform_code);
            const copy = describeAlert(alert, t, locale);
            const critical = alert.severity === "critical";
            return (
              <li
                key={`${alert.account_id}-${alert.code}`}
                className={cx(
                  "flex flex-wrap items-start justify-between gap-3 rounded-xl px-3.5 py-2.5",
                  critical
                    ? "bg-status-rose-background text-status-rose-text"
                    : "bg-status-yellow-background text-status-yellow-text",
                )}
              >
                <div className="flex min-w-0 flex-1 items-start gap-2.5">
                  <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <div className="flex flex-wrap items-center gap-1.5 text-body-2-semibold">
                      <span>{alert.display_name}</span>
                      <span className="text-caption-1-regular opacity-80">
                        {platformName(platform, alert.platform_code, locale)}
                      </span>
                      <span>·</span>
                      <span>{copy.title}</span>
                    </div>
                    <p className="text-caption-1-regular opacity-90">{copy.body}</p>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {alert.code === "missing_snapshots" && onBackfill && (
                    <Button size="xs" variant="secondary" onClick={() => onBackfill(alert.account_id)}>
                      {t("accountAnalytics.alerts.backfillAction")}
                    </Button>
                  )}
                  {!hideAccountLink && (
                    <AppLink
                      href={`/accounts/${encodeURIComponent(alert.account_id)}`}
                      className="inline-flex items-center gap-0.5 rounded-sm text-caption-1-medium underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    >
                      {t("accountAnalytics.alerts.viewAccount")}
                      <RiArrowRightUpLine className="size-3.5" aria-hidden />
                    </AppLink>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}

/** One platform comparison card showing followers, 30d net gain, growth rate, 30d posts, and median ER (docs/04 §6). */
export function AccountComparisonCard({
  card,
  platform,
  onBackfill,
  showDetailLink = true,
}: {
  card: AccountCard;
  platform: Platform | undefined;
  onBackfill?: (card: AccountCard) => void;
  showDetailLink?: boolean;
}) {
  const { t, locale } = useI18n();
  const statusInfo = ACCOUNT_STATUS_CHIP[card.status] ?? { label: "accounts.status.active" as MessageKey, color: "neutral" as const };
  const gainTone =
    card.net_gain_30d == null
      ? "text-text-tertiary"
      : card.net_gain_30d > 0
        ? "text-status-lime-text"
        : card.net_gain_30d < 0
          ? "text-status-rose-text"
          : "text-text-secondary";

  return (
    <article className="flex min-w-0 flex-col gap-3 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-tertiary-default">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2.5">
          <PlatformMark code={card.platform_code} platform={platform} size="sm" />
          <div className="flex min-w-0 flex-col">
            {showDetailLink ? (
              <AppLink
                href={`/accounts/${encodeURIComponent(card.account_id)}`}
                className="truncate text-body-semibold text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              >
                {card.display_name}
              </AppLink>
            ) : (
              <span className="truncate text-body-semibold text-text-primary">{card.display_name}</span>
            )}
            <span className="truncate text-caption-1-regular text-text-tertiary">
              {platformName(platform, card.platform_code, locale)}
              {card.handle ? ` · @${card.handle.replace(/^@/, "")}` : ""}
            </span>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
          {card.incomplete && (
            <Chip
              variant="caption"
              color="yellow"
              className="gap-1"
              title={t("accountAnalytics.cards.incompleteHint")}
            >
              <RiErrorWarningLine className="size-3.5" aria-hidden />
              {t("accountAnalytics.cards.incomplete")}
            </Chip>
          )}
          {card.status !== "active" && (
            <Chip variant="caption" color={statusInfo.color}>
              {t(statusInfo.label)}
            </Chip>
          )}
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-x-3 gap-y-2.5 sm:grid-cols-3">
        <div className="flex flex-col gap-0.5">
          <dt className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cards.currentFollowers")}</dt>
          <dd className="text-title-3-semibold text-text-primary tabular-nums">
            {formatCount(card.current_followers, locale)}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cards.netGain30d")}</dt>
          <dd className={cx("text-headline-semibold tabular-nums", gainTone)}>
            {formatSignedCount(card.net_gain_30d, locale)}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cards.growthRate30d")}</dt>
          <dd className={cx("text-headline-semibold tabular-nums", gainTone)}>
            {formatSignedRate(card.growth_rate_30d)}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cards.postsLast30d")}</dt>
          <dd className="text-body-semibold text-text-primary tabular-nums">
            {card.posts_last_30d.toLocaleString(locale)}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5 sm:col-span-2">
          <dt className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cards.medianEr30d")}</dt>
          <dd className="text-body-semibold text-text-primary tabular-nums">
            {formatRate(card.median_er_last_30d)}
          </dd>
        </div>
      </dl>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-2.5 text-caption-1-regular text-text-tertiary">
        <span>
          {card.latest_snapshot_on && card.latest_source
            ? t("accountAnalytics.cards.latestSnapshot", {
                date: formatDay(card.latest_snapshot_on, locale),
                source: t(SOURCE_LABEL[card.latest_source]),
              })
            : t("accountAnalytics.cards.noSnapshot")}
        </span>
        <div className="flex items-center gap-1.5">
          {onBackfill && (
            <Button size="xs" variant="secondary" leadingIcon={RiEditLine} onClick={() => onBackfill(card)}>
              {t("accountAnalytics.cards.backfill")}
            </Button>
          )}
          {showDetailLink && (
            <AppLink
              href={`/accounts/${encodeURIComponent(card.account_id)}`}
              className="inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-caption-1-medium text-text-secondary outline-none hover:bg-background-secondary-hover hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
            >
              {t("accountAnalytics.cards.detail")}
              <RiArrowRightUpLine className="size-3.5" aria-hidden />
            </AppLink>
          )}
        </div>
      </div>
    </article>
  );
}

/** Platform comparison cards grid section. */
export function AccountComparisonCardsPanel({
  items,
  platforms,
  onBackfill,
}: {
  items: readonly AccountAnalyticsItem[];
  platforms: readonly Platform[];
  onBackfill?: (card: AccountCard) => void;
}) {
  const { t } = useI18n();
  return (
    <Panel title={t("accountAnalytics.cards.title")}>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {items.map((item) => (
          <AccountComparisonCard
            key={item.card.account_id}
            card={item.card}
            platform={platforms.find((p) => p.code === item.card.platform_code)}
            onBackfill={onBackfill}
          />
        ))}
      </div>
    </Panel>
  );
}

/**
 * Weekly publishing cadence alongside each account's verbatim `cadence` profile text (docs/04 §6).
 * Weeks are Monday-anchored in `BANYAN_TIMEZONE`, supplied directly by the backend.
 */
export function WeeklyCadencePanel({
  items,
  platforms,
  showAccountLink = true,
}: {
  items: readonly AccountAnalyticsItem[];
  platforms: readonly Platform[];
  showAccountLink?: boolean;
}) {
  const { t, locale } = useI18n();
  return (
    <Panel title={t("accountAnalytics.cadence.title")}>
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cadence.subtitle")}</p>
      <div className="flex flex-col gap-3">
        {items.map((item) => {
          const platform = platforms.find((p) => p.code === item.card.platform_code);
          const weeks = item.weekly_cadence.slice(-16);
          const totalPosts = item.weekly_cadence.reduce((sum, w) => sum + w.posts, 0);
          const maxPosts = Math.max(1, ...weeks.map((w) => w.posts));
          return (
            <div
              key={item.card.account_id}
              className="flex flex-col gap-2.5 rounded-xl bg-background-primary-default p-3.5 shadow-xs dark:bg-background-tertiary-default"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <PlatformMark code={item.card.platform_code} platform={platform} size="sm" />
                  {showAccountLink ? (
                    <AppLink
                      href={`/accounts/${encodeURIComponent(item.card.account_id)}`}
                      className="truncate text-body-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    >
                      {item.card.display_name}
                    </AppLink>
                  ) : (
                    <span className="truncate text-body-medium text-text-primary">{item.card.display_name}</span>
                  )}
                  <span className="text-caption-1-regular text-text-tertiary">
                    {platformName(platform, item.card.platform_code, locale)}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-caption-1-regular text-text-secondary">
                  <span className="inline-flex items-center gap-1">
                    <RiCalendarCheckLine className="size-3.5 text-foreground-icon-tertiary" aria-hidden />
                    {item.card.cadence ? (
                      <>
                        <span className="text-text-tertiary">{t("accountAnalytics.cadence.targetLabel")}</span>
                        <span className="font-medium text-text-primary">{item.card.cadence}</span>
                      </>
                    ) : (
                      <span className="text-text-tertiary">{t("accountAnalytics.cadence.targetUnset")}</span>
                    )}
                  </span>
                  <Chip variant="caption" color="soft">
                    {t("accountAnalytics.cadence.totalInWindow", { count: totalPosts })}
                  </Chip>
                </div>
              </div>

              {weeks.length === 0 ? (
                <p className="text-caption-1-regular text-text-tertiary">{t("accountAnalytics.cadence.empty")}</p>
              ) : (
                <div className="overflow-x-auto">
                  <ul
                    className="flex min-w-[320px] items-end gap-1.5 pt-2"
                    aria-label={t("accountAnalytics.cadence.recentWeeks", { count: weeks.length })}
                  >
                    {weeks.map((week) => {
                      const heightPct = week.posts > 0 ? Math.max(12, Math.round((week.posts / maxPosts) * 100)) : 4;
                      const dayLabel = formatDay(week.week_start_date, locale, false);
                      return (
                        <li
                          key={week.week_start_date}
                          className="flex min-w-[34px] flex-1 flex-col items-center gap-1"
                          title={`${dayLabel}: ${t("accountAnalytics.cadence.postsCount", { count: week.posts })}`}
                        >
                          <span className="text-caption-1-medium text-text-secondary tabular-nums">
                            {week.posts > 0 ? week.posts : ""}
                          </span>
                          <span className="flex h-16 w-full max-w-[28px] items-end">
                            <span
                              className={cx(
                                "w-full rounded-t-md transition-all",
                                week.posts > 0 ? "bg-accent-500" : "bg-background-secondary-default",
                              )}
                              style={{ height: `${heightPct}%` }}
                            />
                          </span>
                          <span className="truncate text-[10px] text-text-tertiary">{dayLabel}</span>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Panel>
  );
}
