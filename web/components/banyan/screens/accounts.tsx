"use client";

import {
  RiAddLine,
  RiAlertFill,
  RiBarChartBoxLine,
  RiDeleteBinLine,
  RiDownloadCloud2Line,
  RiExternalLinkLine,
  RiKey2Line,
  RiLineChartLine,
  RiLoader4Line,
  RiMore2Fill,
  RiPauseCircleLine,
  RiPencilLine,
  RiPlayCircleLine,
  RiPlugLine,
  RiPulseLine,
  RiStarLine,
  RiUploadCloud2Line,
  RiUserAddLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Avatar } from "@/components/base/avatar/avatar";
import { Badge } from "@/components/base/badges/badge";
import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import {
  Dropdown,
  DropdownDivider,
  DropdownItem,
  DropdownPopover,
  DropdownTrigger,
} from "@/components/base/dropdown/dropdown";
import { MENU_ITEM, MENU_ITEM_INTERACTIVE } from "@/components/base/dropdown/menu-styles";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, formatRelative } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  useAccounts,
  useAllAccountChannels,
  usePlatforms,
  type Account,
  type AccountChannel,
  type AccountCheck,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AccountForm } from "../account-form";
import {
  AccountCollectButton,
  AccountCollectFeedback,
  canCollectAccount,
  useAccountCollect,
} from "../accounts/account-collect-control";
import { AccountCredentialsModal, credentialExpiryState } from "../accounts/account-credentials-modal";
import { AccountSnapshotsModal } from "../accounts/account-snapshots-modal";
import { channelDisplayName } from "../channels/labels";
import { AppLink, appLink, navigate } from "../link";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { ConfirmDelete } from "../ui/confirm";
import { useNotice } from "../ui/notice";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const STATUS: Record<Account["status"], { label: MessageKey; color: "lime" | "yellow" | "rose" | "neutral" }> = {
  active: { label: "accounts.status.active", color: "lime" },
  expiring: { label: "accounts.status.expiring", color: "yellow" },
  expired: { label: "accounts.status.expired", color: "rose" },
  disabled: { label: "accounts.status.disabled", color: "neutral" },
};

/** `/accounts`: accounts grouped by platform, with API credentials & health checks (docs/04, docs/10 §3). */
export function AccountsScreen() {
  const { t } = useI18n();
  const accounts = useAccounts();
  const platforms = usePlatforms();
  const links = useAllAccountChannels(accounts.data);
  const [editing, setEditing] = useState<Account | "new" | null>(null);
  const [credentialsAccountId, setCredentialsAccountId] = useState<string | null>(null);
  const [snapshotsAccountId, setSnapshotsAccountId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Account | null>(null);
  const client = useQueryClient();
  const notify = useNotice();

  const credentialsAccount = useMemo(
    () => (credentialsAccountId ? (accounts.data ?? []).find((a) => a.id === credentialsAccountId) ?? null : null),
    [accounts.data, credentialsAccountId],
  );
  const snapshotsAccount = useMemo(
    () => (snapshotsAccountId ? (accounts.data ?? []).find((a) => a.id === snapshotsAccountId) ?? null : null),
    [accounts.data, snapshotsAccountId],
  );

  const expiredCount = useMemo(
    () => (accounts.data ?? []).filter((a) => a.status === "expired").length,
    [accounts.data],
  );
  const expiringCount = useMemo(
    () => (accounts.data ?? []).filter((a) => a.status === "expiring").length,
    [accounts.data],
  );

  const groups = useMemo(() => {
    const byCode = new Map<string, Account[]>();
    for (const account of accounts.data ?? []) {
      byCode.set(account.platform_code, [...(byCode.get(account.platform_code) ?? []), account]);
    }
    // Registry order first; a platform the registry no longer lists still shows its accounts.
    const order = [...(platforms.data ?? []).map((p) => p.code), ...byCode.keys()];
    return [...new Set(order)]
      .filter((code) => byCode.has(code))
      .map((code) => ({
        code,
        platform: platforms.data?.find((p) => p.code === code),
        accounts: byCode.get(code) ?? [],
      }));
  }, [accounts.data, platforms.data]);

  const headerActions = (
    <>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiLineChartLine} {...appLink("/analytics")}>
        {t("accounts.analyticsLink")}
      </ButtonLink>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiUploadCloud2Line} {...appLink("/analytics/imports")}>
        {t("accounts.importCsvLink")}
      </ButtonLink>
      {/* The form's platform list comes from the registry, so it opens once that has loaded. */}
      <Button size="small" leadingIcon={RiAddLine} disabled={!platforms.data} onClick={() => setEditing("new")}>
        {t("accounts.add")}
      </Button>
    </>
  );

  return (
    <>
      <PageHeader title={t("accounts.title")} subtitle={t("accounts.subtitle")} actions={headerActions} />

      {expiredCount > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-status-rose-background px-4 py-3 text-body-2-medium text-status-rose-text"
        >
          <span className="flex items-center gap-2">
            <RiAlertFill className="size-4 shrink-0" aria-hidden />
            {t("accounts.expiredBannerTitle", { count: expiredCount })}
          </span>
          <AppLink href="/settings/channels" className="inline-flex items-center gap-1 underline underline-offset-2">
            <RiPlugLine className="size-4" aria-hidden />
            {t("accounts.health.manageChannels")}
          </AppLink>
        </div>
      )}

      {expiringCount > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-status-yellow-background px-4 py-3 text-body-2-medium text-status-yellow-text"
        >
          <span className="flex items-center gap-2">
            <RiAlertFill className="size-4 shrink-0" aria-hidden />
            {t("accounts.expiringBannerTitle", { count: expiringCount })}
          </span>
          <AppLink href="/settings/channels" className="inline-flex items-center gap-1 underline underline-offset-2">
            <RiPlugLine className="size-4" aria-hidden />
            {t("accounts.health.manageChannels")}
          </AppLink>
        </div>
      )}

      {accounts.isPending || platforms.isPending ? (
        <div className="flex flex-col gap-4">
          <Skeleton className="h-[148px]" />
          <Skeleton className="h-[148px]" />
        </div>
      ) : accounts.isError || platforms.isError ? (
        <ErrorState
          error={accounts.error ?? platforms.error}
          onRetry={() => {
            void accounts.refetch();
            void platforms.refetch();
          }}
        />
      ) : groups.length === 0 ? (
        <EmptyState
          icon={RiUserAddLine}
          title={t("accounts.emptyTitle")}
          body={t("accounts.emptyBody")}
          action={
            <Button size="small" leadingIcon={RiAddLine} onClick={() => setEditing("new")}>
              {t("accounts.addFirst")}
            </Button>
          }
        />
      ) : (
        groups.map((group) => (
          <PlatformGroup
            key={group.code}
            code={group.code}
            platform={group.platform}
            accounts={group.accounts}
            linksByAccount={links.byAccount}
            onEdit={setEditing}
            onCredentials={(account) => setCredentialsAccountId(account.id)}
            onSnapshots={(account) => setSnapshotsAccountId(account.id)}
            onDelete={setDeleting}
          />
        ))
      )}

      {editing !== null && (
        <AccountForm
          account={editing === "new" ? null : editing}
          platforms={platforms.data ?? []}
          onClose={() => setEditing(null)}
        />
      )}

      {credentialsAccount && (
        <AccountCredentialsModal account={credentialsAccount} onClose={() => setCredentialsAccountId(null)} />
      )}

      {snapshotsAccount && (
        <AccountSnapshotsModal account={snapshotsAccount} onClose={() => setSnapshotsAccountId(null)} />
      )}

      <ConfirmDelete
        isOpen={deleting !== null}
        onClose={() => setDeleting(null)}
        title={t("accounts.deleteTitle", { name: deleting?.display_name ?? "" })}
        description={t(deleting?.is_default ? "accounts.deleteBodyDefault" : "accounts.deleteBody")}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          if (!deleting) return;
          await api(`/accounts/${deleting.id}`, { method: "DELETE" });
          await client.invalidateQueries({ queryKey: keys.accounts });
          await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
          await client.invalidateQueries({ queryKey: keys.overview });
          notify(t("accounts.deleted"));
        }}
      />
    </>
  );
}

function PlatformGroup({
  code,
  platform,
  accounts,
  linksByAccount,
  onEdit,
  onCredentials,
  onSnapshots,
  onDelete,
}: {
  code: string;
  platform: Platform | undefined;
  accounts: Account[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  onEdit: (account: Account) => void;
  onCredentials: (account: Account) => void;
  onSnapshots: (account: Account) => void;
  onDelete: (account: Account) => void;
}) {
  const { t, locale } = useI18n();
  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          <PlatformMark code={code} platform={platform} size="sm" />
          {platformName(platform, code, locale)}
          <Badge>{accounts.length}</Badge>
        </span>
      }
    >
      <ul className="flex flex-col gap-2">
        {accounts.map((account) => (
          <AccountRow
            key={account.id}
            account={account}
            accountLinks={linksByAccount.get(account.id) ?? []}
            onEdit={onEdit}
            onCredentials={onCredentials}
            onSnapshots={onSnapshots}
            onDelete={onDelete}
          />
        ))}
      </ul>
      {accounts.length > 1 && !accounts.some((a) => a.is_default) && (
        <p className="px-1 text-caption-1-regular text-text-tertiary">{t("accounts.noDefault")}</p>
      )}
    </Panel>
  );
}

function AccountRow({
  account,
  accountLinks,
  onEdit,
  onCredentials,
  onSnapshots,
  onDelete,
}: {
  account: Account;
  accountLinks: readonly AccountChannel[];
  onEdit: (account: Account) => void;
  onCredentials: (account: Account) => void;
  onSnapshots: (account: Account) => void;
  onDelete: (account: Account) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const collect = useAccountCollect(account);
  const [menuOpen, setMenuOpen] = useState(false);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const status = STATUS[account.status];
  const disabled = account.status === "disabled";
  const isExpired = account.status === "expired";
  const isExpiring = account.status === "expiring";

  const hasEnabledAutoChannel = accountLinks.some(
    (link) => link.channel.enabled && (link.channel.kind === "api" || link.channel.kind === "mcp"),
  );
  const hasApiLink = accountLinks.some((link) => link.channel.kind === "api");
  const isApiCapable = account.platform_code === "x" || hasApiLink || account.has_credentials;
  const canCheckHealth = !disabled && (hasEnabledAutoChannel || (account.platform_code === "x" && account.has_credentials));
  const canCollect = canCollectAccount(account, accountLinks);

  const expiryState = credentialExpiryState(account.credential_expires_at);
  const authMode = account.credential_meta?.auth_mode;
  const authModeLabel =
    authMode === "oauth1a"
      ? t("accounts.credentials.modeOAuth1a")
      : authMode === "oauth2"
        ? t("accounts.credentials.modeOAuth2")
        : account.credential_kind
          ? t(`accounts.credentials.kind.${account.credential_kind}`)
          : "";

  async function patch(body: Record<string, unknown>, done: MessageKey) {
    setMenuOpen(false);
    setError(null);
    try {
      await api(`/accounts/${account.id}`, { method: "PATCH", body });
      await client.invalidateQueries({ queryKey: keys.accounts });
      await client.invalidateQueries({ queryKey: keys.overview });
      notify(t(done));
    } catch (err) {
      setError(errorMessage(err, t));
    }
  }

  async function checkHealthNow() {
    setMenuOpen(false);
    setChecking(true);
    setError(null);
    setCheckError(null);
    try {
      const result = await api<AccountCheck>(`/accounts/${encodeURIComponent(account.id)}/check`, {
        method: "POST",
        body: {},
      });
      await client.invalidateQueries({ queryKey: keys.accounts });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.overview });

      if (!result.checked) {
        notify(t("accounts.health.checkedSkipped"), "info");
      } else if (result.error) {
        setCheckError(result.error);
        if (result.status === "expired") notify(t("accounts.health.checkedExpired"), "info");
        else if (result.status === "expiring") notify(t("accounts.health.checkedExpiring"), "info");
        else notify(t("accounts.health.checkedUnknown"), "info");
      } else if (result.status === "expired") {
        notify(t("accounts.health.checkedExpired"), "info");
      } else if (result.status === "expiring") {
        notify(t("accounts.health.checkedExpiring"), "info");
      } else if (result.health_status === "unknown" || result.health_status === "down") {
        notify(t("accounts.health.checkedUnknown"), "info");
      } else if (result.status === "active") {
        notify(t("accounts.health.checkedActive"));
      } else {
        notify(t("accounts.health.checkedUnknown"), "info");
      }
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setChecking(false);
    }
  }

  const credFacts: string[] = [];
  if (account.has_credentials) {
    if (authModeLabel) credFacts.push(authModeLabel);
    if (account.credential_rotated_at) {
      credFacts.push(
        `${t("accounts.credentials.currentRotated")}${t("common.colon")}${formatDateTime(account.credential_rotated_at, locale)}`,
      );
    }
    if (account.credential_expires_at) {
      credFacts.push(
        `${t("accounts.credentials.currentExpires")}${t("common.colon")}${formatDateTime(account.credential_expires_at, locale)}`,
      );
    }
  }

  return (
    <li
      className={cx(
        "flex flex-col gap-2.5 rounded-xl bg-background-primary-default px-3.5 py-3 shadow-xs dark:bg-background-tertiary-default",
        disabled && "opacity-70",
        isExpired && "ring-1 ring-status-rose-text/40",
        isExpiring && "ring-1 ring-status-yellow-text/40",
      )}
    >
      <div className="flex flex-wrap items-start gap-3">
        <Avatar
          size="lg"
          src={account.avatar_url ?? undefined}
          initials={Array.from(account.display_name)[0]?.toUpperCase()}
        />
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <AppLink
              href={`/accounts/${encodeURIComponent(account.id)}`}
              className="truncate rounded-sm text-body-semibold text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
            >
              {account.display_name}
            </AppLink>
            {account.handle && (
              <span className="truncate text-body-2-regular text-text-tertiary">
                @{account.handle.replace(/^@/, "")}
              </span>
            )}
            {account.is_default && (
              <Chip variant="caption" color="blue">
                {t("accounts.default")}
              </Chip>
            )}
            <Chip variant="caption" color={status.color}>
              {t(status.label)}
            </Chip>
            {isApiCapable && (
              <Chip
                variant="caption"
                color={
                  !account.has_credentials
                    ? "soft"
                    : expiryState === "expired"
                      ? "rose"
                      : expiryState === "expiring"
                        ? "yellow"
                        : "lime"
                }
              >
                {account.has_credentials
                  ? expiryState === "expired"
                    ? t("accounts.credentials.expiredChip")
                    : expiryState === "expiring"
                      ? t("accounts.credentials.expiringChip")
                      : t("accounts.credentials.configuredBadge")
                  : t("accounts.credentials.notConfiguredBadge")}
              </Chip>
            )}
          </div>
          {account.positioning ? (
            <p className="line-clamp-2 text-body-2-regular text-text-secondary">{account.positioning}</p>
          ) : (
            <p className="text-body-2-regular text-text-tertiary">{t("accounts.noPositioning")}</p>
          )}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-regular text-text-tertiary">
            {account.cadence && (
              <span>
                {t("fields.cadence")} · {account.cadence}
              </span>
            )}
            {accountLinks.length > 0 && (
              <span>
                {t("accounts.health.linkedChannel", {
                  channels: accountLinks
                    .map((l) => channelDisplayName(l.channel, t))
                    .join(t("common.listSeparator")),
                })}
              </span>
            )}
            {canCheckHealth ? (
              <span>
                {account.last_verified_at
                  ? t("accounts.health.lastVerified", { time: formatRelative(account.last_verified_at, locale) })
                  : t("accounts.health.neverVerified")}
              </span>
            ) : !disabled ? (
              <span>{t("accounts.health.manualNote")}</span>
            ) : null}
          </div>
          {credFacts.length > 0 && (
            <p className="text-caption-1-regular text-text-tertiary">{credFacts.join(" · ")}</p>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {canCollect && (
            <AccountCollectButton
              collecting={collect.collecting}
              onCollect={() => void collect.collectNow(false)}
            />
          )}
          <Button
            size="small"
            variant="secondary"
            leadingIcon={RiBarChartBoxLine}
            onClick={() => onSnapshots(account)}
          >
            {t("accounts.snapshots.button")}
          </Button>
          {isApiCapable && (
            <Button
              size="small"
              variant={account.has_credentials ? "secondary" : "primary"}
              leadingIcon={RiKey2Line}
              onClick={() => onCredentials(account)}
            >
              {t("accounts.credentials.button")}
            </Button>
          )}
          {canCheckHealth && (
            <Button
              size="small"
              variant="secondary"
              leadingIcon={checking ? RiLoader4Line : RiPulseLine}
              disabled={checking}
              onClick={() => void checkHealthNow()}
            >
              {checking ? t("accounts.health.checking") : t("accounts.health.checkNow")}
            </Button>
          )}
          <Dropdown isOpen={menuOpen} onOpenChange={setMenuOpen}>
            <DropdownTrigger
              aria-label={t("accounts.actions", { name: account.display_name })}
              className="inline-flex size-8 shrink-0 items-center justify-center rounded-2lg border border-border-button-default bg-background-primary-default text-foreground-icon-primary shadow-xs hover:bg-background-primary-hover"
            >
              <RiMore2Fill className="size-4" aria-hidden />
            </DropdownTrigger>
            <DropdownPopover aria-label={t("accounts.actions", { name: account.display_name })} placement="bottom end">
              <DropdownItem
                onSelect={() => {
                  setMenuOpen(false);
                  navigate(`/accounts/${encodeURIComponent(account.id)}`);
                }}
              >
                <RiLineChartLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                {t("accounts.viewDetail")}
              </DropdownItem>
              <DropdownItem
                onSelect={() => {
                  setMenuOpen(false);
                  onSnapshots(account);
                }}
              >
                <RiBarChartBoxLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                {t("accounts.snapshots.button")}
              </DropdownItem>
              {canCollect && (
                <DropdownItem
                  onSelect={() => {
                    setMenuOpen(false);
                    void collect.collectNow(false);
                  }}
                >
                  <RiDownloadCloud2Line className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.collect.button")}
                </DropdownItem>
              )}
              <DropdownItem
                onSelect={() => {
                  setMenuOpen(false);
                  onEdit(account);
                }}
              >
                <RiPencilLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                {t("accounts.edit")}
              </DropdownItem>
              {isApiCapable && (
                <DropdownItem
                  onSelect={() => {
                    setMenuOpen(false);
                    onCredentials(account);
                  }}
                >
                  <RiKey2Line className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.credentials.button")}
                </DropdownItem>
              )}
              {canCheckHealth && (
                <DropdownItem onSelect={() => void checkHealthNow()}>
                  <RiPulseLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.health.checkNow")}
                </DropdownItem>
              )}
              {!account.is_default && !disabled && (
                <DropdownItem onSelect={() => void patch({ is_default: true }, "accounts.madeDefault")}>
                  <RiStarLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.makeDefault")}
                </DropdownItem>
              )}
              {disabled ? (
                <DropdownItem onSelect={() => void patch({ status: "active" }, "accounts.enabledDone")}>
                  <RiPlayCircleLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.enable")}
                </DropdownItem>
              ) : (
                <DropdownItem onSelect={() => void patch({ status: "disabled" }, "accounts.disabledDone")}>
                  <RiPauseCircleLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.disable")}
                </DropdownItem>
              )}
              {account.profile_url && (
                <a
                  href={account.profile_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => setMenuOpen(false)}
                  className={cx(MENU_ITEM, MENU_ITEM_INTERACTIVE)}
                >
                  <RiExternalLinkLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("accounts.openProfile")}
                </a>
              )}
              <DropdownDivider />
              <DropdownItem
                onSelect={() => {
                  setMenuOpen(false);
                  onDelete(account);
                }}
                className="text-text-destructive"
              >
                <RiDeleteBinLine className="size-5" aria-hidden />
                {t("common.delete")}
              </DropdownItem>
            </DropdownPopover>
          </Dropdown>
        </div>
      </div>

      {(isExpired || isExpiring) && (
        <p
          role="alert"
          className={cx(
            "flex items-start gap-2 rounded-lg px-3 py-2 text-caption-1-medium",
            isExpired
              ? "bg-status-rose-background text-status-rose-text"
              : "bg-status-yellow-background text-status-yellow-text",
          )}
        >
          <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{t(isExpired ? "accounts.expiredRowAlert" : "accounts.expiringRowAlert")}</span>
        </p>
      )}

      {checkError && (
        <p role="alert" className="rounded-lg bg-status-orange-background px-3 py-2 text-caption-1-regular text-status-orange-text">
          {checkError}
        </p>
      )}

      <AccountCollectFeedback
        cooldown={collect.cooldown}
        error={collect.collectError}
        collecting={collect.collecting}
        onForceCollect={() => void collect.collectNow(true)}
        onDismissCooldown={collect.dismissCooldown}
      />

      {error && (
        <p role="alert" className="text-caption-1-medium text-text-error-primary">
          {error}
        </p>
      )}
    </li>
  );
}
