"use client";

import { RiAlertFill, RiCloseLine, RiDownloadCloud2Line, RiLoader4Line } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { api, ApiError, errorMessage } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, type Account, type AccountChannel, type AccountCollectOut } from "@/lib/queries";

import { formatCount } from "../analytics/numbers";
import { useNotice } from "../ui/notice";

export interface CollectCooldown {
  retryAfterS: number | null;
  nextAllowedAt: string | null;
  consecutiveFailures: number;
}

/** True when the account has an enabled default collecting channel (`api` or `mcp`, docs/04 §5). */
export function hasDefaultCollectChannel(links: readonly AccountChannel[]): boolean {
  return links.some(
    (link) =>
      link.is_default_collect &&
      link.channel.enabled &&
      (link.channel.kind === "api" || link.channel.kind === "mcp"),
  );
}

/** Matches backend `prepare_account_collect_ticket`: active/expiring account + enabled default api/mcp collect channel. */
export function canCollectAccount(account: Account, links: readonly AccountChannel[]): boolean {
  return (account.status === "active" || account.status === "expiring") && hasDefaultCollectChannel(links);
}

function parseCooldownDetails(details: unknown): CollectCooldown {
  if (!details || typeof details !== "object" || Array.isArray(details)) {
    return { retryAfterS: null, nextAllowedAt: null, consecutiveFailures: 0 };
  }
  const rec = details as Record<string, unknown>;
  return {
    retryAfterS: typeof rec.retry_after_s === "number" ? rec.retry_after_s : null,
    nextAllowedAt: typeof rec.next_allowed_at === "string" ? rec.next_allowed_at : null,
    consecutiveFailures: typeof rec.consecutive_failures === "number" ? rec.consecutive_failures : 0,
  };
}

/**
 * Shared state and action for `POST /api/v1/accounts/{id}/collect` (docs/04 §5).
 * Handles 1-hour cooldown / failure backoff (`429 COLLECT_RATE_LIMITED`) with an explicit force retry.
 */
export function useAccountCollect(account: Account) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [collecting, setCollecting] = useState(false);
  const [cooldown, setCooldown] = useState<CollectCooldown | null>(null);
  const [collectError, setCollectError] = useState<string | null>(null);

  async function collectNow(force = false) {
    setCollecting(true);
    setCollectError(null);
    if (force) setCooldown(null);
    try {
      const result = await api<AccountCollectOut>(`/accounts/${encodeURIComponent(account.id)}/collect`, {
        method: "POST",
        body: { force },
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.accounts }),
        client.invalidateQueries({ queryKey: keys.account(account.id) }),
        client.invalidateQueries({ queryKey: keys.accountSnapshotsAll }),
        client.invalidateQueries({ queryKey: keys.analyticsAll }),
        client.invalidateQueries({ queryKey: keys.overview }),
      ]);
      setCooldown(null);
      if (result.collected) {
        if (result.snapshot?.followers != null) {
          notify(t("accounts.collect.successFollowers", { count: formatCount(result.snapshot.followers, locale) }));
        } else {
          notify(t("accounts.collect.success"));
        }
      } else {
        const reason = result.error?.trim();
        const message =
          reason && result.consecutive_failures > 1
            ? t("accounts.collect.failedWithRetries", { count: result.consecutive_failures, error: reason })
            : reason
              ? t("accounts.collect.failedReason", { error: reason })
              : t("accounts.collect.failed");
        setCollectError(message);
        notify(t("accounts.collect.failed"), "info");
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === "COLLECT_RATE_LIMITED") {
        setCooldown(parseCooldownDetails(err.details));
      } else {
        setCollectError(errorMessage(err, t));
      }
    } finally {
      setCollecting(false);
    }
  }

  return {
    collecting,
    cooldown,
    collectError,
    collectNow,
    dismissCooldown: () => setCooldown(null),
    clearError: () => setCollectError(null),
  };
}

/** Trigger button for immediate collection (`立即采集`). */
export function AccountCollectButton({
  collecting,
  onCollect,
  size = "small",
}: {
  collecting: boolean;
  onCollect: () => void;
  size?: "xs" | "small" | "medium";
}) {
  const { t } = useI18n();
  return (
    <Button
      size={size}
      variant="secondary"
      leadingIcon={collecting ? RiLoader4Line : RiDownloadCloud2Line}
      disabled={collecting}
      onClick={onCollect}
    >
      {collecting ? t("accounts.collect.collecting") : t("accounts.collect.button")}
    </Button>
  );
}

/** Inline cooldown notice (with force-retry option) and error banner for account collection. */
export function AccountCollectFeedback({
  cooldown,
  error,
  collecting,
  onForceCollect,
  onDismissCooldown,
}: {
  cooldown: CollectCooldown | null;
  error: string | null;
  collecting: boolean;
  onForceCollect: () => void;
  onDismissCooldown: () => void;
}) {
  const { t, locale } = useI18n();
  if (!cooldown && !error) return null;

  const minutes = cooldown?.retryAfterS != null ? Math.max(1, Math.ceil(cooldown.retryAfterS / 60)) : null;

  return (
    <div className="flex flex-col gap-1.5">
      {cooldown && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-status-yellow-background px-3 py-2 text-caption-1-medium text-status-yellow-text"
        >
          <span className="flex min-w-0 flex-1 items-start gap-2">
            <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span className="flex flex-col gap-0.5">
              <span>
                {minutes != null && cooldown.nextAllowedAt
                  ? t("accounts.collect.rateLimited", {
                      minutes,
                      next: formatDateTime(cooldown.nextAllowedAt, locale),
                    })
                  : t("accounts.collect.rateLimitedNoTime")}
              </span>
              {cooldown.consecutiveFailures >= 3 && (
                <span className="text-caption-1-regular">
                  {t("accounts.collect.consecutiveFailuresNote", { count: cooldown.consecutiveFailures })}
                </span>
              )}
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-1">
            <Button size="xs" variant="secondary" disabled={collecting} onClick={onForceCollect}>
              {collecting ? t("accounts.collect.collecting") : t("accounts.collect.forceButton")}
            </Button>
            <IconButton
              size="small"
              icon={RiCloseLine}
              aria-label={t("common.close")}
              onClick={onDismissCooldown}
            />
          </span>
        </div>
      )}
      {error && (
        <p
          role="alert"
          className="rounded-lg bg-status-orange-background px-3 py-2 text-caption-1-regular text-status-orange-text"
        >
          {error}
        </p>
      )}
    </div>
  );
}
