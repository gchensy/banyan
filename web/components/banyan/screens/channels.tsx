"use client";

import {
  RiAddLine,
  RiAlertLine,
  RiBarChartLine,
  RiDeleteBinLine,
  RiLinkUnlinkM,
  RiMore2Fill,
  RiPauseCircleLine,
  RiPencilLine,
  RiPlayCircleLine,
  RiPulseLine,
  RiQrCodeLine,
  RiRefreshLine,
  RiShieldCheckLine,
  RiStarLine,
  RiUserAddLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import {
  Dropdown,
  DropdownDivider,
  DropdownItem,
  DropdownPopover,
  DropdownTrigger,
} from "@/components/base/dropdown/dropdown";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  useAccounts,
  useAllAccountChannels,
  useChannels,
  usePlatforms,
  type Account,
  type AccountChannel,
  type Channel,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { useCurrentUser } from "../auth";
import { BindAccountsModal } from "../channels/bind-accounts-modal";
import { ChannelCheckModal } from "../channels/channel-check-modal";
import { channelConfiguredPlatform, isHighRiskPlatform } from "../channels/channel-config-fields";
import { DeleteChannelModal, EditChannelModal, PairingModal } from "../channels/channel-dialogs";
import { CreateChannelModal } from "../channels/channel-wizard";
import {
  CHANNEL_KIND,
  channelDisplayName,
  ChannelHealthChip,
  ChannelKindChip,
  ChannelScopeChip,
} from "../channels/labels";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { ErrorState, Skeleton } from "../ui/states";

/**
 * `/settings/channels`: manage publish & collect channels (`extension`, `mcp`, `api`, built-in
 * `manual`), run health checks & discovery, bind local accounts, and pick default publish/collect
 * channels (docs/10 §4, docs/03 §8, docs/05 §5.2–§5.4, docs/08 §5).
 */
export function ChannelsScreen() {
  const { t } = useI18n();
  const { user } = useCurrentUser();
  const isAdmin = user.role === "admin";
  const client = useQueryClient();
  const notify = useNotice();
  const channels = useChannels();
  const accounts = useAccounts();
  const platforms = usePlatforms();
  const links = useAllAccountChannels(accounts.data);

  const [creating, setCreating] = useState(false);
  const [pairing, setPairing] = useState<Channel | null>(null);
  const [checking, setChecking] = useState<Channel | null>(null);
  const [binding, setBinding] = useState<Channel | null>(null);
  const [editing, setEditing] = useState<Channel | null>(null);
  const [disabling, setDisabling] = useState<Channel | null>(null);
  const [deleting, setDeleting] = useState<Channel | null>(null);

  const accountsById = useMemo(
    () => new Map((accounts.data ?? []).map((account) => [account.id, account])),
    [accounts.data],
  );
  const platformsByCode = useMemo(
    () => new Map((platforms.data ?? []).map((platform) => [platform.code, platform])),
    [platforms.data],
  );

  // User-created channels first; the built-in manual fallback stays visible at the end.
  const orderedChannels = useMemo(() => {
    const list = channels.data ?? [];
    return [...list.filter((c) => !c.built_in), ...list.filter((c) => c.built_in)];
  }, [channels.data]);

  // Accounts with no default publish channel on any linked channel publish via built-in Manual.
  const manualAccounts = useMemo(() => {
    return (accounts.data ?? []).filter((account) => {
      const accountLinks = links.byAccount.get(account.id) ?? [];
      return !accountLinks.some((link) => link.is_default_publish);
    });
  }, [accounts.data, links.byAccount]);

  const loading = channels.isPending || accounts.isPending || platforms.isPending || links.isPending;
  const loadError = channels.error ?? accounts.error ?? platforms.error ?? links.error;

  const refreshing = channels.isFetching || links.isFetching;

  return (
    <>
      <PageHeader
        title={t("channels.title")}
        subtitle={t("channels.subtitle")}
        actions={
          <>
            <Button
              variant="secondary"
              size="small"
              leadingIcon={RiRefreshLine}
              disabled={refreshing}
              onClick={() => {
                void channels.refetch();
                void links.refetch();
              }}
            >
              {t("channels.actions.refresh")}
            </Button>
            <Button size="small" leadingIcon={RiAddLine} onClick={() => setCreating(true)}>
              {t("channels.create")}
            </Button>
          </>
        }
      />

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="flex min-w-0 flex-col gap-3">
          {loading ? (
            <>
              <Skeleton className="h-[180px]" />
              <Skeleton className="h-[160px]" />
            </>
          ) : loadError ? (
            <ErrorState
              error={loadError}
              onRetry={() => {
                void channels.refetch();
                void accounts.refetch();
                void platforms.refetch();
                void links.refetch();
              }}
            />
          ) : (
            <ul className="flex flex-col gap-3">
              {orderedChannels.map((channel) => (
                <ChannelCard
                  key={channel.id}
                  channel={channel}
                  isAdmin={isAdmin}
                  boundLinks={links.byChannel.get(channel.id) ?? []}
                  manualAccounts={channel.built_in ? manualAccounts : []}
                  accountsById={accountsById}
                  platforms={platforms.data ?? []}
                  platformsByCode={platformsByCode}
                  onPair={() => setPairing(channel)}
                  onCheck={() => setChecking(channel)}
                  onBind={() => setBinding(channel)}
                  onEdit={() => setEditing(channel)}
                  onDisable={() => setDisabling(channel)}
                  onDelete={() => setDeleting(channel)}
                />
              ))}
            </ul>
          )}
        </div>

        <Panel title={t("channels.about.title")}>
          <div className="flex flex-col gap-3 text-body-2-regular text-text-secondary">
            <p>{t("channels.about.how")}</p>
            <p>{t("channels.about.permissions")}</p>
            <p>{t("channels.about.humanInLoop")}</p>
          </div>
        </Panel>
      </div>

      {creating && (
        <CreateChannelModal
          role={user.role}
          accounts={accounts.data ?? []}
          platforms={platforms.data ?? []}
          linksByAccount={links.byAccount}
          linksByChannel={links.byChannel}
          onClose={() => setCreating(false)}
        />
      )}

      {pairing && <PairingModal channel={pairing} onClose={() => setPairing(null)} />}

      {checking && (
        <ChannelCheckModal
          channel={checking}
          accounts={accounts.data ?? []}
          platforms={platforms.data ?? []}
          boundLinks={links.byChannel.get(checking.id) ?? []}
          onClose={() => setChecking(null)}
        />
      )}

      {binding && (
        <BindAccountsModal
          channel={binding}
          accounts={accounts.data ?? []}
          platforms={platforms.data ?? []}
          linksByAccount={links.byAccount}
          boundLinks={links.byChannel.get(binding.id) ?? []}
          onClose={() => setBinding(null)}
        />
      )}

      {editing && (
        <EditChannelModal
          channel={editing}
          platforms={platforms.data ?? []}
          onClose={() => setEditing(null)}
        />
      )}

      {disabling && (
        <ConfirmDelete
          isOpen
          onClose={() => setDisabling(null)}
          title={t("channels.edit.disableTitle", { name: disabling.name })}
          description={t("channels.edit.disableWarning")}
          confirmLabel={t("channels.actions.disable")}
          icon={RiPauseCircleLine}
          onConfirm={async () => {
            await api(`/channels/${encodeURIComponent(disabling.id)}`, {
              method: "PATCH",
              body: { enabled: false },
            });
            await client.invalidateQueries({ queryKey: keys.channels });
            await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
            notify(t("channels.edit.disabledDone"));
          }}
        />
      )}

      {deleting && <DeleteChannelModal channel={deleting} onClose={() => setDeleting(null)} />}
    </>
  );
}

function ChannelCard({
  channel,
  isAdmin,
  boundLinks,
  manualAccounts,
  accountsById,
  platforms,
  platformsByCode,
  onPair,
  onCheck,
  onBind,
  onEdit,
  onDisable,
  onDelete,
}: {
  channel: Channel;
  isAdmin: boolean;
  boundLinks: readonly AccountChannel[];
  manualAccounts: readonly Account[];
  accountsById: ReadonlyMap<string, Account>;
  platforms: readonly Platform[];
  platformsByCode: ReadonlyMap<string, Platform>;
  onPair: () => void;
  onCheck: () => void;
  onBind: () => void;
  onEdit: () => void;
  onDisable: () => void;
  onDelete: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [menuOpen, setMenuOpen] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const KindIcon = CHANNEL_KIND[channel.kind].icon;
  const displayName = channelDisplayName(channel, t);
  const isMcpOrApi = channel.kind === "mcp" || channel.kind === "api";
  const canManage = channel.manageable && (channel.kind === "extension" || isAdmin);
  const canBind =
    !channel.built_in && (channel.kind === "extension" ? channel.manageable : canManage || channel.is_shared);

  async function enableChannel() {
    setMenuOpen(false);
    setBusyKey("enable");
    setError(null);
    try {
      await api(`/channels/${encodeURIComponent(channel.id)}`, {
        method: "PATCH",
        body: { enabled: true },
      });
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(t("channels.edit.enabledDone"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusyKey(null);
    }
  }

  async function setDefaultPublish(account: Account, isDefault: boolean) {
    setBusyKey(`pub:${account.id}`);
    setError(null);
    try {
      await api(`/accounts/${encodeURIComponent(account.id)}/channels/${encodeURIComponent(channel.id)}`, {
        method: "PATCH",
        body: { is_default_publish: isDefault },
      });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(
        isDefault
          ? t("channels.bound.madeDefault", { channel: displayName, account: account.display_name })
          : t("channels.bound.clearedDefault", { account: account.display_name }),
      );
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusyKey(null);
    }
  }

  async function setDefaultCollect(account: Account, isDefault: boolean) {
    setBusyKey(`col:${account.id}`);
    setError(null);
    try {
      await api(`/accounts/${encodeURIComponent(account.id)}/channels/${encodeURIComponent(channel.id)}`, {
        method: "PATCH",
        body: { is_default_collect: isDefault },
      });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(
        isDefault
          ? t("channels.bound.madeDefaultCollect", { channel: displayName, account: account.display_name })
          : t("channels.bound.clearedDefaultCollect", { account: account.display_name }),
      );
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusyKey(null);
    }
  }

  async function unbind(account: Account) {
    setBusyKey(`unbind:${account.id}`);
    setError(null);
    try {
      await api(`/accounts/${encodeURIComponent(account.id)}/channels/${encodeURIComponent(channel.id)}`, {
        method: "DELETE",
      });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(t("channels.bound.unlinked", { account: account.display_name, channel: displayName }));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusyKey(null);
    }
  }

  const facts: string[] = [];
  if (!channel.built_in) {
    if (channel.kind === "extension") {
      facts.push(
        channel.paired_at
          ? t("channels.meta.pairedAt", { time: formatDateTime(channel.paired_at, locale) })
          : t("channels.meta.notPaired"),
      );
      if (channel.extension_version) {
        facts.push(t("channels.version", { version: channel.extension_version }));
      }
      facts.push(
        channel.health_checked_at
          ? t("channels.meta.lastSeen", { time: formatRelative(channel.health_checked_at, locale) })
          : t("channels.meta.neverSeen"),
      );
    } else if (channel.kind === "mcp") {
      const cfg = channel.config_public ?? {};
      const transport = String(cfg.transport ?? "").toLowerCase();
      if (transport === "stdio" && typeof cfg.command === "string" && cfg.command) {
        facts.push(t("channels.card.transportStdio", { command: cfg.command }));
      } else if (transport === "http" && typeof cfg.url === "string" && cfg.url) {
        facts.push(t("channels.card.transportHttp", { url: cfg.url }));
      }
      const platformCode = channelConfiguredPlatform(channel);
      if (platformCode) {
        facts.push(
          t("channels.card.platform", {
            platform: platformName(platformsByCode.get(platformCode), platformCode, locale),
          }),
        );
      }
      const rawToolMap = cfg.tool_map;
      if (rawToolMap && typeof rawToolMap === "object" && !Array.isArray(rawToolMap)) {
        const count = Object.values(rawToolMap).filter((v) => typeof v === "string" && v.trim()).length;
        facts.push(t("channels.card.toolsMapped", { count }));
      }
      if (channel.has_secrets) {
        facts.push(t("channels.card.secretsCount", { count: channel.secret_keys?.length || 1 }));
      }
      facts.push(
        channel.health_checked_at
          ? t("channels.meta.lastChecked", { time: formatRelative(channel.health_checked_at, locale) })
          : t("channels.meta.neverChecked"),
      );
    } else if (channel.kind === "api") {
      const cfg = channel.config_public ?? {};
      facts.push(
        t("channels.card.platform", {
          platform: platformName(platformsByCode.get("x"), "x", locale),
        }),
      );
      if (typeof cfg.api_base_url === "string" && cfg.api_base_url) {
        facts.push(t("channels.card.customApiBase", { url: cfg.api_base_url }));
      }
      if (channel.has_secrets) {
        facts.push(t("channels.card.secretsCount", { count: channel.secret_keys?.length || 1 }));
      }
      facts.push(
        channel.health_checked_at
          ? t("channels.meta.lastChecked", { time: formatRelative(channel.health_checked_at, locale) })
          : t("channels.meta.neverChecked"),
      );
    }
  }

  return (
    <li
      className={cx(
        "flex flex-col gap-4 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-secondary-default",
        !channel.enabled && "opacity-75",
      )}
    >
      <div className="flex flex-wrap items-start gap-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-background-secondary-default dark:bg-background-tertiary-default">
          <KindIcon className="size-5 text-foreground-icon-secondary" aria-hidden />
        </span>

        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <h2 className="truncate text-headline-semibold text-text-primary">{displayName}</h2>
            <ChannelKindChip kind={channel.kind} />
            <ChannelScopeChip channel={channel} />
            {!channel.enabled && (
              <Chip variant="caption" color="neutral">
                {t("channels.disabled")}
              </Chip>
            )}
            <ChannelHealthChip channel={channel} />
          </div>

          {channel.built_in ? (
            <p className="text-body-2-regular text-text-secondary">{t("channels.manualDescription")}</p>
          ) : (
            <p className="break-all text-caption-1-regular text-text-tertiary">{facts.join(" · ")}</p>
          )}
        </div>

        {(canManage || canBind) && (
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {channel.kind === "extension" && canManage && (
              <Button
                size="small"
                variant={channel.paired_at ? "secondary" : "primary"}
                leadingIcon={RiQrCodeLine}
                disabled={!channel.enabled}
                onClick={onPair}
              >
                {t(channel.paired_at ? "channels.actions.repair" : "channels.actions.pair")}
              </Button>
            )}
            {isMcpOrApi && isAdmin && (
              <Button size="small" variant="secondary" leadingIcon={RiPulseLine} onClick={onCheck}>
                {t("channels.actions.check")}
              </Button>
            )}
            {canBind && (
              <Button size="small" variant="secondary" leadingIcon={RiUserAddLine} onClick={onBind}>
                {t("channels.actions.bindAccounts")}
              </Button>
            )}
            {canManage && (
              <Dropdown isOpen={menuOpen} onOpenChange={setMenuOpen}>
                <DropdownTrigger
                  aria-label={t("channels.actions.menu", { name: displayName })}
                  className="inline-flex size-8 shrink-0 items-center justify-center rounded-2lg border border-border-button-default bg-background-primary-default text-foreground-icon-primary shadow-xs hover:bg-background-primary-hover"
                >
                  <RiMore2Fill className="size-4" aria-hidden />
                </DropdownTrigger>
                <DropdownPopover aria-label={t("channels.actions.menu", { name: displayName })} placement="bottom end">
                  <DropdownItem
                    onSelect={() => {
                      setMenuOpen(false);
                      onEdit();
                    }}
                  >
                    <RiPencilLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                    {t("channels.actions.edit")}
                  </DropdownItem>
                  {channel.enabled ? (
                    <DropdownItem
                      onSelect={() => {
                        setMenuOpen(false);
                        onDisable();
                      }}
                    >
                      <RiPauseCircleLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                      {t("channels.actions.disable")}
                    </DropdownItem>
                  ) : (
                    <DropdownItem onSelect={() => void enableChannel()}>
                      <RiPlayCircleLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                      {t("channels.actions.enable")}
                    </DropdownItem>
                  )}
                  <DropdownDivider />
                  <DropdownItem
                    onSelect={() => {
                      setMenuOpen(false);
                      onDelete();
                    }}
                    className="text-text-destructive"
                  >
                    <RiDeleteBinLine className="size-5" aria-hidden />
                    {t("channels.actions.delete")}
                  </DropdownItem>
                </DropdownPopover>
              </Dropdown>
            )}
          </div>
        )}
      </div>

      {!channel.enabled && channel.kind === "extension" && (
        <p className="text-caption-1-regular text-text-tertiary">{t("channels.pairing.disabledHint")}</p>
      )}

      {channel.health_error && channel.health_status !== "ok" && (
        <p
          role="alert"
          className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2 text-body-2-regular text-status-orange-text"
        >
          <RiAlertLine className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{channel.health_error}</span>
        </p>
      )}

      <FormError message={error} />

      <div className="flex flex-col gap-2 border-t border-separator-border pt-3">
        {channel.built_in ? (
          <>
            <span className="text-caption-1-medium text-text-secondary">
              {t("channels.bound.manualTitle", { count: manualAccounts.length })}
            </span>
            {manualAccounts.length === 0 ? (
              <p className="text-caption-1-regular text-text-tertiary">{t("channels.bound.manualEmpty")}</p>
            ) : (
              <ul className="flex flex-wrap gap-2">
                {manualAccounts.map((account) => {
                  const platform = platformsByCode.get(account.platform_code);
                  return (
                    <li
                      key={account.id}
                      className="flex items-center gap-2 rounded-xl bg-background-secondary-default px-2.5 py-1.5 dark:bg-background-tertiary-default"
                    >
                      <PlatformMark code={account.platform_code} platform={platform} size="sm" />
                      <span className="text-body-2-medium text-text-primary">{account.display_name}</span>
                      <span className="text-caption-1-regular text-text-tertiary">
                        {platformName(platform, account.platform_code, locale)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        ) : (
          <>
            <span className="text-caption-1-medium text-text-secondary">
              {t("channels.bound.title", { count: boundLinks.length })}
            </span>
            {boundLinks.length === 0 ? (
              <p className="text-caption-1-regular text-text-tertiary">
                {t(isMcpOrApi ? "channels.card.emptyMcpApi" : "channels.bound.empty")}
              </p>
            ) : (
              <ul className="flex flex-col gap-2">
                {boundLinks.map((link) => {
                  const account = accountsById.get(link.account_id);
                  if (!account) return null;
                  const platform = platformsByCode.get(account.platform_code);
                  const highRiskBlocked = isMcpOrApi && isHighRiskPlatform(account.platform_code, platforms);
                  const rowBusy =
                    busyKey === `pub:${account.id}` ||
                    busyKey === `col:${account.id}` ||
                    busyKey === `unbind:${account.id}`;
                  return (
                    <li
                      key={link.account_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-background-secondary-default px-3 py-2 dark:bg-background-tertiary-default"
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <PlatformMark code={account.platform_code} platform={platform} size="sm" />
                        <div className="flex min-w-0 flex-col gap-0.5">
                          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
                            <span className="truncate text-body-2-medium text-text-primary">{account.display_name}</span>
                            {account.handle && (
                              <span className="truncate text-caption-1-regular text-text-tertiary">
                                @{account.handle.replace(/^@/, "")}
                              </span>
                            )}
                            <span className="text-caption-1-regular text-text-tertiary">
                              {platformName(platform, account.platform_code, locale)}
                            </span>
                            {link.is_default_publish && (
                              <Chip variant="caption" color="blue">
                                {t("channels.bound.defaultBadge")}
                              </Chip>
                            )}
                            {link.is_default_collect && (
                              <Chip variant="caption" color="cyan">
                                {t("channels.bound.defaultCollectBadge")}
                              </Chip>
                            )}
                          </div>
                          {(link.remote_account_id || highRiskBlocked) && (
                            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption-1-regular">
                              {link.remote_account_id && (
                                <span className="font-mono text-text-tertiary">
                                  {t("channels.bound.remoteIdLabel", { id: link.remote_account_id })}
                                </span>
                              )}
                              {highRiskBlocked && (
                                <span className="inline-flex items-center gap-1 text-status-orange-text">
                                  <RiShieldCheckLine className="size-3.5 shrink-0" aria-hidden />
                                  {t("channels.bound.highRiskNoPublish")}
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                      <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                        {!highRiskBlocked &&
                          (link.is_default_publish ? (
                            <Button
                              variant="ghost"
                              size="xs"
                              disabled={rowBusy}
                              onClick={() => void setDefaultPublish(account, false)}
                            >
                              {t("channels.bound.clearDefault")}
                            </Button>
                          ) : (
                            <Button
                              variant="secondary"
                              size="xs"
                              leadingIcon={RiStarLine}
                              disabled={rowBusy}
                              onClick={() => void setDefaultPublish(account, true)}
                            >
                              {t("channels.bound.setDefault")}
                            </Button>
                          ))}
                        {isMcpOrApi &&
                          (link.is_default_collect ? (
                            <Button
                              variant="ghost"
                              size="xs"
                              disabled={rowBusy}
                              onClick={() => void setDefaultCollect(account, false)}
                            >
                              {t("channels.bound.clearDefaultCollect")}
                            </Button>
                          ) : (
                            <Button
                              variant="secondary"
                              size="xs"
                              leadingIcon={RiBarChartLine}
                              disabled={rowBusy}
                              onClick={() => void setDefaultCollect(account, true)}
                            >
                              {t("channels.bound.setDefaultCollect")}
                            </Button>
                          ))}
                        <Button
                          variant="ghost"
                          size="xs"
                          leadingIcon={RiLinkUnlinkM}
                          disabled={rowBusy}
                          onClick={() => void unbind(account)}
                        >
                          {t("channels.bound.unbind")}
                        </Button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}
      </div>
    </li>
  );
}
