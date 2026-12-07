"use client";

import {
  RiAddLine,
  RiArrowLeftLine,
  RiExternalLinkLine,
  RiKey2Line,
  RiLineChartLine,
  RiPencilLine,
  RiUploadCloud2Line,
  RiUserSmileLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Avatar } from "@/components/base/avatar/avatar";
import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { api, ApiError } from "@/lib/api";
import { formatDay } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  useAccount,
  useAccountChannels,
  usePlatforms,
  useSingleAccountAnalytics,
  type Account,
  type AccountSnapshot,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AccountForm } from "../account-form";
import {
  AccountCollectButton,
  AccountCollectFeedback,
  canCollectAccount,
  useAccountCollect,
} from "../accounts/account-collect-control";
import { AccountCredentialsModal } from "../accounts/account-credentials-modal";
import { AccountSnapshotHistory, ManualSnapshotForm } from "../accounts/account-snapshots-modal";
import {
  AccountAlertsPanel,
  AccountComparisonCard,
  WeeklyCadencePanel,
} from "../analytics/account-analytics-views";
import { GrowthCurveChart } from "../analytics/growth-curve-chart";
import { channelDisplayName } from "../channels/labels";
import { AppLink, appLink } from "../link";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import type { ScreenProps } from "../routes";
import { ConfirmDelete } from "../ui/confirm";
import { useNotice } from "../ui/notice";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const STATUS: Record<Account["status"], { label: MessageKey; color: "lime" | "yellow" | "rose" | "neutral" }> = {
  active: { label: "accounts.status.active", color: "lime" },
  expiring: { label: "accounts.status.expiring", color: "yellow" },
  expired: { label: "accounts.status.expired", color: "rose" },
  disabled: { label: "accounts.status.disabled", color: "neutral" },
};

const PRESET_DAYS = [30, 90, 180, 365] as const;

/** `/accounts/[id]`: single account profile, channels, collection, growth curve, cadence, alerts, and snapshots (docs/04, docs/10 §3). */
export function AccountDetailScreen({ params }: ScreenProps) {
  const { t } = useI18n();
  const id = params.id ?? "";
  const account = useAccount(id);
  const channels = useAccountChannels(id);
  const platforms = usePlatforms();

  if (account.isPending || platforms.isPending) {
    return (
      <>
        <Skeleton className="h-[72px]" />
        <Skeleton className="h-[180px]" />
        <Skeleton className="h-[320px]" />
      </>
    );
  }

  if (account.isError) {
    if (account.error instanceof ApiError && account.error.status === 404) {
      return (
        <EmptyState
          icon={RiUserSmileLine}
          title={t("accounts.detail.notFoundTitle")}
          body={t("accounts.detail.notFoundBody")}
          action={
            <ButtonLink size="small" leadingIcon={RiArrowLeftLine} {...appLink("/accounts")}>
              {t("accounts.detail.backToAccounts")}
            </ButtonLink>
          }
        />
      );
    }
    return <ErrorState error={account.error} onRetry={() => void account.refetch()} />;
  }

  return (
    <AccountDetailBody
      account={account.data}
      accountLinks={channels.data ?? []}
      platforms={platforms.data ?? []}
    />
  );
}

function AccountDetailBody({
  account,
  accountLinks,
  platforms,
}: {
  account: Account;
  accountLinks: NonNullable<ReturnType<typeof useAccountChannels>["data"]>;
  platforms: NonNullable<ReturnType<typeof usePlatforms>["data"]>;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [days, setDays] = useState<number>(90);
  const [editing, setEditing] = useState(false);
  const [credentialsOpen, setCredentialsOpen] = useState(false);
  const [showBackfill, setShowBackfill] = useState(false);
  const [deletingSnapshot, setDeletingSnapshot] = useState<AccountSnapshot | null>(null);

  const analytics = useSingleAccountAnalytics(account.id, { days });
  const collect = useAccountCollect(account);

  const platform = platforms.find((p) => p.code === account.platform_code);
  const status = STATUS[account.status];
  const canCollect = canCollectAccount(account, accountLinks);
  const hasApiLink = accountLinks.some((link) => link.channel.kind === "api");
  const isApiCapable = account.platform_code === "x" || hasApiLink || account.has_credentials;

  const singleItem = useMemo(
    () =>
      analytics.data
        ? [
            {
              card: analytics.data.card,
              series: analytics.data.series,
              weekly_cadence: analytics.data.weekly_cadence,
              alerts: analytics.data.alerts,
            },
          ]
        : [],
    [analytics.data],
  );

  const actions = (
    <>
      {canCollect && (
        <AccountCollectButton collecting={collect.collecting} onCollect={() => void collect.collectNow(false)} />
      )}
      <Button
        size="small"
        variant="secondary"
        leadingIcon={RiAddLine}
        onClick={() => setShowBackfill((prev) => !prev)}
      >
        {t("accounts.snapshots.addTitle")}
      </Button>
      {isApiCapable && (
        <Button size="small" variant="secondary" leadingIcon={RiKey2Line} onClick={() => setCredentialsOpen(true)}>
          {t("accounts.credentials.button")}
        </Button>
      )}
      <Button size="small" variant="secondary" leadingIcon={RiPencilLine} onClick={() => setEditing(true)}>
        {t("accounts.edit")}
      </Button>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiLineChartLine} {...appLink("/analytics")}>
        {t("accounts.detail.allAnalytics")}
      </ButtonLink>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiUploadCloud2Line} {...appLink("/analytics/imports")}>
        {t("accountAnalytics.importCsv")}
      </ButtonLink>
    </>
  );

  return (
    <>
      <div className="px-1">
        <AppLink
          href="/accounts"
          className="inline-flex items-center gap-1 rounded-sm text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
        >
          <RiArrowLeftLine className="size-3.5" aria-hidden />
          {t("accounts.detail.backToAccounts")}
        </AppLink>
      </div>

      <PageHeader
        title={account.display_name}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <PlatformMark code={account.platform_code} platform={platform} size="sm" />
            <span>{platformName(platform, account.platform_code, locale)}</span>
            {account.handle && <span>@{account.handle.replace(/^@/, "")}</span>}
            {account.is_default && (
              <Chip variant="caption" color="blue">
                {t("accounts.default")}
              </Chip>
            )}
            <Chip variant="caption" color={status.color}>
              {t(status.label)}
            </Chip>
            {account.profile_url && (
              <a
                href={account.profile_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-caption-1-medium text-status-blue-text hover:underline"
              >
                {t("accounts.openProfile")}
                <RiExternalLinkLine className="size-3.5" aria-hidden />
              </a>
            )}
          </span>
        }
        actions={actions}
      />

      <AccountCollectFeedback
        cooldown={collect.cooldown}
        error={collect.collectError}
        collecting={collect.collecting}
        onForceCollect={() => void collect.collectNow(true)}
        onDismissCooldown={collect.dismissCooldown}
      />

      {/* Profile & Linked Channels */}
      <Panel title={t("accounts.detail.profileTitle")}>
        <div className="flex flex-wrap items-start gap-4">
          <Avatar
            size="lg"
            src={account.avatar_url ?? undefined}
            initials={Array.from(account.display_name)[0]?.toUpperCase()}
          />
          <dl className="grid min-w-0 flex-1 gap-x-6 gap-y-3 text-body-2-regular sm:grid-cols-2 lg:grid-cols-3">
            <div className="flex flex-col gap-0.5">
              <dt className="text-caption-1-medium text-text-tertiary">{t("accounts.detail.positioningLabel")}</dt>
              <dd className="text-text-primary">{account.positioning || t("accounts.noPositioning")}</dd>
            </div>
            <div className="flex flex-col gap-0.5">
              <dt className="text-caption-1-medium text-text-tertiary">{t("accounts.detail.cadenceLabel")}</dt>
              <dd className="text-text-primary">{account.cadence || t("accounts.detail.cadenceUnset")}</dd>
            </div>
            {account.notes && (
              <div className="flex flex-col gap-0.5">
                <dt className="text-caption-1-medium text-text-tertiary">{t("accounts.detail.notesLabel")}</dt>
                <dd className="whitespace-pre-wrap text-text-secondary">{account.notes}</dd>
              </div>
            )}
            <div className="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
              <dt className="text-caption-1-medium text-text-tertiary">{t("accounts.detail.channelsLabel")}</dt>
              <dd className="flex flex-wrap items-center gap-1.5">
                {accountLinks.length === 0 ? (
                  <span className="text-text-tertiary">{t("accounts.detail.noChannels")}</span>
                ) : (
                  accountLinks.map((link) => (
                    <span
                      key={link.channel.id}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-separator-border bg-background-primary-default px-2.5 py-1 text-caption-1-medium text-text-primary dark:bg-background-tertiary-default"
                    >
                      <span>{channelDisplayName(link.channel, t)}</span>
                      {link.is_default_publish && (
                        <Chip variant="caption" color="blue">
                          {t("accounts.detail.defaultPublish")}
                        </Chip>
                      )}
                      {link.is_default_collect && (
                        <Chip variant="caption" color="lime">
                          {t("accounts.detail.defaultCollect")}
                        </Chip>
                      )}
                    </span>
                  ))
                )}
              </dd>
            </div>
          </dl>
        </div>
      </Panel>

      {/* Date Range Control for Analytics */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1">
        <SegmentedControl
          aria-label={t("accountAnalytics.filters.range")}
          selectedKeys={[String(days)]}
          onSelectionChange={(keys) => {
            const [next] = [...keys];
            if (next) setDays(Number(next));
          }}
        >
          {PRESET_DAYS.map((d) => (
            <SegmentedControlItem key={d} id={String(d)}>
              {t("accountAnalytics.filters.days", { days: d })}
            </SegmentedControlItem>
          ))}
        </SegmentedControl>
        {analytics.data && (
          <span className="text-caption-1-regular text-text-tertiary">
            {t("accountAnalytics.filters.rangeLabel", {
              since: formatDay(analytics.data.since, locale),
              until: formatDay(analytics.data.until, locale),
              tz: analytics.data.timezone,
            })}
          </span>
        )}
      </div>

      {/* Analytics Content */}
      {analytics.isPending ? (
        <div className="flex flex-col gap-4">
          <Skeleton className="h-[180px]" />
          <Skeleton className="h-[320px]" />
        </div>
      ) : analytics.isError ? (
        <ErrorState error={analytics.error} onRetry={() => void analytics.refetch()} />
      ) : (
        <div className={cx("flex flex-col gap-4", analytics.isPlaceholderData && "opacity-75")}>
          {analytics.data.alerts.length > 0 && (
            <AccountAlertsPanel
              alerts={analytics.data.alerts}
              platforms={platforms}
              hideAccountLink
              onBackfill={() => setShowBackfill(true)}
            />
          )}

          <AccountComparisonCard
            card={analytics.data.card}
            platform={platform}
            showDetailLink={false}
            onBackfill={() => setShowBackfill(true)}
          />

          <GrowthCurveChart items={singleItem} platforms={platforms} />

          <WeeklyCadencePanel items={singleItem} platforms={platforms} showAccountLink={false} />
        </div>
      )}

      {/* Manual Snapshot Backfill + Snapshot History */}
      <Panel
        title={
          <span className="flex flex-wrap items-center justify-between gap-2">
            <span>{t("accounts.snapshots.historyTitle")}</span>
            {!showBackfill && (
              <Button size="small" leadingIcon={RiAddLine} onClick={() => setShowBackfill(true)}>
                {t("accounts.snapshots.addTitle")}
              </Button>
            )}
          </span>
        }
      >
        {showBackfill && (
          <ManualSnapshotForm
            accountId={account.id}
            onSaved={() => setShowBackfill(false)}
            onCancel={() => setShowBackfill(false)}
          />
        )}
        <AccountSnapshotHistory accountId={account.id} onRequestDelete={setDeletingSnapshot} hideTitle />
      </Panel>

      {editing && (
        <AccountForm
          account={account}
          platforms={platforms}
          onClose={() => {
            setEditing(false);
            void client.invalidateQueries({ queryKey: keys.account(account.id) });
          }}
        />
      )}

      {credentialsOpen && (
        <AccountCredentialsModal
          account={account}
          onClose={() => {
            setCredentialsOpen(false);
            void client.invalidateQueries({ queryKey: keys.account(account.id) });
          }}
        />
      )}

      <ConfirmDelete
        isOpen={deletingSnapshot !== null}
        onClose={() => setDeletingSnapshot(null)}
        title={t("accounts.snapshots.deleteTitle")}
        description={t("accounts.snapshots.deleteBody", {
          date: deletingSnapshot ? formatDay(deletingSnapshot.captured_on, locale) : "",
        })}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          if (!deletingSnapshot) return;
          await api(
            `/accounts/${encodeURIComponent(account.id)}/snapshots/${encodeURIComponent(deletingSnapshot.id)}`,
            { method: "DELETE" },
          );
          await Promise.all([
            client.invalidateQueries({ queryKey: keys.accountSnapshotsAll }),
            client.invalidateQueries({ queryKey: keys.analyticsAll }),
            client.invalidateQueries({ queryKey: keys.overview }),
          ]);
          notify(t("accounts.snapshots.deleted"));
        }}
      />
    </>
  );
}
