"use client";

import { RiShieldCheckLine, RiUserAddLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  type Account,
  type AccountChannel,
  type Channel,
  type Platform,
} from "@/lib/queries";

import { appLink } from "../link";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { EmptyState } from "../ui/states";
import { channelConfiguredPlatform, isHighRiskPlatform } from "./channel-config-fields";
import { channelDisplayName } from "./labels";

const MAX_LINK_BATCH = 50;

export interface AccountBindPref {
  defaultPublish: boolean;
  defaultCollect: boolean;
  remoteAccountId: string;
}

function isSubmittingKind(kind: Channel["kind"]): boolean {
  return kind === "mcp" || kind === "api";
}

export function buildInitialBindPrefs(
  channel: Pick<Channel, "id" | "kind">,
  accounts: readonly Account[],
  platforms: readonly Platform[],
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>,
): Record<string, AccountBindPref> {
  const submitting = isSubmittingKind(channel.kind);
  const prefs: Record<string, AccountBindPref> = {};
  for (const account of accounts) {
    const links = linksByAccount.get(account.id) ?? [];
    const existing = links.find((l) => l.channel.id === channel.id);
    const highRisk = submitting && isHighRiskPlatform(account.platform_code, platforms);
    if (existing) {
      prefs[account.id] = {
        defaultPublish: highRisk ? false : existing.is_default_publish,
        defaultCollect: existing.is_default_collect,
        remoteAccountId: existing.remote_account_id ?? "",
      };
    } else {
      const hasOtherPub = links.some((l) => l.is_default_publish);
      const hasOtherCol = links.some((l) => l.is_default_collect);
      prefs[account.id] = {
        defaultPublish: highRisk ? false : !hasOtherPub,
        defaultCollect: submitting ? !hasOtherCol : false,
        remoteAccountId: "",
      };
    }
  }
  return prefs;
}

/**
 * Reusable platform-grouped checklist for choosing which local accounts belong to a channel,
 * along with per-account `is_default_publish`, `is_default_collect`, and optional `remote_account_id`.
 */
export function AccountBinder({
  channel,
  accounts,
  platforms,
  linksByAccount,
  selected,
  prefs,
  onChange,
  onPrefsChange,
  onNavigate,
}: {
  channel: Pick<Channel, "id" | "kind" | "config_public">;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  selected: ReadonlySet<string>;
  prefs: Readonly<Record<string, AccountBindPref>>;
  onChange: (next: Set<string>) => void;
  onPrefsChange: (next: Record<string, AccountBindPref>) => void;
  onNavigate?: () => void;
}) {
  const { t, locale } = useI18n();
  const submitting = isSubmittingKind(channel.kind);
  const restrictedPlatformCode = channelConfiguredPlatform(channel);
  const restrictedPlatform = restrictedPlatformCode
    ? platforms.find((p) => p.code === restrictedPlatformCode)
    : undefined;

  const eligibleAccounts = useMemo(() => {
    if (!restrictedPlatformCode) return accounts;
    return accounts.filter((a) => a.platform_code === restrictedPlatformCode);
  }, [accounts, restrictedPlatformCode]);

  const groups = useMemo(() => {
    const byCode = new Map<string, Account[]>();
    for (const account of eligibleAccounts) {
      byCode.set(account.platform_code, [...(byCode.get(account.platform_code) ?? []), account]);
    }
    const order = [...platforms.map((p) => p.code), ...byCode.keys()];
    return [...new Set(order)]
      .filter((code) => byCode.has(code))
      .map((code) => ({
        code,
        platform: platforms.find((p) => p.code === code),
        accounts: byCode.get(code) ?? [],
      }));
  }, [eligibleAccounts, platforms]);

  if (eligibleAccounts.length === 0) {
    const toAccounts = appLink("/accounts");
    const restrictedName = restrictedPlatformCode
      ? platformName(restrictedPlatform, restrictedPlatformCode, locale)
      : "";
    return (
      <EmptyState
        icon={RiUserAddLine}
        title={
          restrictedPlatformCode
            ? t("channels.bind.noEligibleTitle", { platform: restrictedName })
            : t("channels.bind.noAccountsTitle")
        }
        body={
          restrictedPlatformCode
            ? t("channels.bind.noEligibleBody", { platform: restrictedName })
            : t("channels.bind.noAccountsBody")
        }
        action={
          <ButtonLink
            size="small"
            href={toAccounts.href}
            onClick={(event) => {
              toAccounts.onClick(event);
              if (event.defaultPrevented) onNavigate?.();
            }}
          >
            {t("channels.bind.toAccounts")}
          </ButtonLink>
        }
      />
    );
  }

  function toggle(id: string, on: boolean) {
    const next = new Set(selected);
    if (on) next.add(id);
    else next.delete(id);
    onChange(next);
  }

  function updatePref(accountId: string, patch: Partial<AccountBindPref>) {
    const current = prefs[accountId] ?? { defaultPublish: false, defaultCollect: false, remoteAccountId: "" };
    onPrefsChange({ ...prefs, [accountId]: { ...current, ...patch } });
  }

  return (
    <div className="flex flex-col gap-3">
      {restrictedPlatformCode && (
        <p className="rounded-xl bg-status-blue-background px-3 py-2 text-caption-1-medium text-status-blue-text">
          {t("channels.bind.platformRestricted", {
            platform: platformName(restrictedPlatform, restrictedPlatformCode, locale),
          })}
        </p>
      )}
      {groups.map((group) => {
        const groupHighRisk = submitting && isHighRiskPlatform(group.code, platforms);
        return (
          <fieldset
            key={group.code}
            className="flex flex-col gap-2 rounded-2xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default"
          >
            <legend className="mb-1 flex items-center gap-2 text-body-medium text-text-primary">
              <PlatformMark code={group.code} platform={group.platform} size="sm" />
              {platformName(group.platform, group.code, locale)}
              {groupHighRisk && (
                <Chip variant="caption" color="orange">
                  {t("publish.risk.high")}
                </Chip>
              )}
            </legend>
            {groupHighRisk && (
              <p className="flex items-start gap-1.5 rounded-lg bg-status-orange-background px-2.5 py-1.5 text-caption-1-regular text-status-orange-text">
                <RiShieldCheckLine className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                <span>{t("channels.bind.highRiskPublishExplain")}</span>
              </p>
            )}
            {group.accounts.map((account) => {
              const links = linksByAccount.get(account.id) ?? [];
              const defaultLink = links.find((l) => l.is_default_publish);
              const defaultCollectLink = links.find((l) => l.is_default_collect);
              const otherCount = links.filter((l) => l.channel.id !== channel.id).length;
              const checked = selected.has(account.id);
              const pref = prefs[account.id] ?? {
                defaultPublish: false,
                defaultCollect: false,
                remoteAccountId: "",
              };
              return (
                <div
                  key={account.id}
                  className="flex flex-col gap-2 rounded-xl bg-background-primary-default px-3 py-2.5 shadow-xs dark:bg-background-secondary-default"
                >
                  <Checkbox
                    isSelected={checked}
                    onChange={(on) => toggle(account.id, on)}
                    className="min-w-0 flex-1 items-start"
                  >
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-body-medium text-text-primary">{account.display_name}</span>
                        {account.handle && (
                          <span className="truncate text-caption-1-regular text-text-tertiary">
                            @{account.handle.replace(/^@/, "")}
                          </span>
                        )}
                        {account.status !== "active" && (
                          <Chip
                            variant="caption"
                            color={
                              account.status === "disabled"
                                ? "neutral"
                                : account.status === "expired"
                                  ? "rose"
                                  : "yellow"
                            }
                          >
                            {t(`accounts.status.${account.status}`)}
                          </Chip>
                        )}
                      </span>
                      <span className="text-caption-1-regular text-text-tertiary">
                        {[
                          defaultLink
                            ? t("channels.bind.currentDefault", { channel: channelDisplayName(defaultLink.channel, t) })
                            : t("channels.bind.manualDefault"),
                          submitting && defaultCollectLink
                            ? t("channels.bind.currentDefaultCollect", {
                                channel: channelDisplayName(defaultCollectLink.channel, t),
                              })
                            : "",
                          otherCount > 0 ? t("channels.bind.otherChannelCount", { count: otherCount }) : "",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </span>
                  </Checkbox>

                  {checked && (
                    <div className="flex flex-col gap-2 border-t border-separator-border pt-2 ps-6">
                      <div className="flex flex-wrap items-center gap-4">
                        <Checkbox
                          isSelected={groupHighRisk ? false : pref.defaultPublish}
                          isDisabled={groupHighRisk}
                          onChange={(defaultPublish) => updatePref(account.id, { defaultPublish })}
                        >
                          <span className="text-caption-1-medium text-text-secondary">
                            {t("channels.bind.defaultPublishToggle")}
                          </span>
                        </Checkbox>
                        {submitting && (
                          <Checkbox
                            isSelected={pref.defaultCollect}
                            onChange={(defaultCollect) => updatePref(account.id, { defaultCollect })}
                          >
                            <span className="text-caption-1-medium text-text-secondary">
                              {t("channels.bind.defaultCollectToggle")}
                            </span>
                          </Checkbox>
                        )}
                      </div>
                      {submitting && (
                        <Input
                          size="small"
                          label={t("channels.bind.remoteIdInput")}
                          placeholder={t("channels.bind.remoteIdPlaceholder")}
                          value={pref.remoteAccountId}
                          onChange={(remoteAccountId) => updatePref(account.id, { remoteAccountId })}
                          inputDir="ltr"
                        />
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </fieldset>
        );
      })}
    </div>
  );
}

/** Persist additions, flag updates, remote_account_id changes, and removals for a channel's accounts. */
export async function saveChannelBindings({
  channel,
  selected,
  prefs,
  existingLinks,
  accountsById,
  platforms,
}: {
  channel: Pick<Channel, "id" | "kind">;
  selected: ReadonlySet<string>;
  prefs: Readonly<Record<string, AccountBindPref>>;
  existingLinks: ReadonlyMap<string, AccountChannel>;
  accountsById: ReadonlyMap<string, Account>;
  platforms: readonly Platform[];
}): Promise<void> {
  const submitting = isSubmittingKind(channel.kind);
  const toAdd = [...selected].filter((id) => !existingLinks.has(id));
  const toKeep = [...selected].filter((id) => existingLinks.has(id));
  const toRemove = [...existingLinks.keys()].filter((id) => !selected.has(id));

  // Group additions by (defaultPublish, defaultCollect) so each batch matches AccountLinkIn cleanly.
  const buckets = new Map<string, { pub: boolean; col: boolean; ids: string[] }>();
  for (const accountId of toAdd) {
    const account = accountsById.get(accountId);
    const highRisk = submitting && isHighRiskPlatform(account?.platform_code, platforms);
    const pref = prefs[accountId];
    const pub = highRisk ? false : Boolean(pref?.defaultPublish);
    const col = submitting ? Boolean(pref?.defaultCollect) : false;
    const key = `${pub ? 1 : 0}:${col ? 1 : 0}`;
    const bucket = buckets.get(key);
    if (bucket) bucket.ids.push(accountId);
    else buckets.set(key, { pub, col, ids: [accountId] });
  }

  for (const bucket of buckets.values()) {
    for (let i = 0; i < bucket.ids.length; i += MAX_LINK_BATCH) {
      const batch = bucket.ids.slice(i, i + MAX_LINK_BATCH);
      const remoteIds: Record<string, string> = {};
      for (const id of batch) {
        const rid = prefs[id]?.remoteAccountId.trim();
        if (rid) remoteIds[id] = rid;
      }
      await api(`/channels/${encodeURIComponent(channel.id)}/accounts`, {
        method: "POST",
        body: {
          account_ids: batch,
          ...(Object.keys(remoteIds).length > 0 ? { remote_account_ids: remoteIds } : {}),
          is_default_publish: bucket.pub,
          is_default_collect: bucket.col,
        },
      });
    }
  }

  for (const accountId of toKeep) {
    const existing = existingLinks.get(accountId);
    const pref = prefs[accountId];
    if (!existing || !pref) continue;
    const account = accountsById.get(accountId);
    const highRisk = submitting && isHighRiskPlatform(account?.platform_code, platforms);

    const nextRemote = pref.remoteAccountId.trim();
    if (submitting && nextRemote && nextRemote !== (existing.remote_account_id ?? "")) {
      await api(`/channels/${encodeURIComponent(channel.id)}/accounts`, {
        method: "POST",
        body: {
          account_ids: [accountId],
          remote_account_ids: { [accountId]: nextRemote },
        },
      });
    }

    const patchBody: { is_default_publish?: boolean; is_default_collect?: boolean } = {};
    const targetPub = highRisk ? false : pref.defaultPublish;
    if (targetPub !== existing.is_default_publish) patchBody.is_default_publish = targetPub;
    if (submitting && pref.defaultCollect !== existing.is_default_collect) {
      patchBody.is_default_collect = pref.defaultCollect;
    }
    if (Object.keys(patchBody).length > 0) {
      await api(`/accounts/${encodeURIComponent(accountId)}/channels/${encodeURIComponent(channel.id)}`, {
        method: "PATCH",
        body: patchBody,
      });
    }
  }

  for (const accountId of toRemove) {
    await api(`/accounts/${encodeURIComponent(accountId)}/channels/${encodeURIComponent(channel.id)}`, {
      method: "DELETE",
    });
  }
}

/** Modal for binding, configuring defaults, and unbinding local accounts on an existing channel. */
export function BindAccountsModal({
  channel,
  accounts,
  platforms,
  linksByAccount,
  boundLinks,
  onClose,
}: {
  channel: Channel;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  boundLinks: readonly AccountChannel[];
  onClose: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const existingMap = useMemo(() => new Map(boundLinks.map((link) => [link.account_id, link])), [boundLinks]);
  const accountsById = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const [selected, setSelected] = useState<Set<string>>(() => new Set(existingMap.keys()));
  const [prefs, setPrefs] = useState<Record<string, AccountBindPref>>(() =>
    buildInitialBindPrefs(channel, accounts, platforms, linksByAccount),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submitting = isSubmittingKind(channel.kind);
  const dirty = useMemo(() => {
    for (const id of selected) {
      const existing = existingMap.get(id);
      if (!existing) return true;
      const pref = prefs[id];
      if (!pref) continue;
      if (pref.defaultPublish !== existing.is_default_publish) return true;
      if (submitting && pref.defaultCollect !== existing.is_default_collect) return true;
      if (submitting && pref.remoteAccountId.trim() && pref.remoteAccountId.trim() !== (existing.remote_account_id ?? "")) {
        return true;
      }
    }
    for (const id of existingMap.keys()) {
      if (!selected.has(id)) return true;
    }
    return false;
  }, [selected, existingMap, prefs, submitting]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!dirty) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await saveChannelBindings({
        channel,
        selected,
        prefs,
        existingLinks: existingMap,
        accountsById,
        platforms,
      });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      await client.invalidateQueries({ queryKey: keys.channels });
      notify(t("channels.bound.linked", { channel: channel.name }));
      onClose();
    } catch (err) {
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const restrictedCode = channelConfiguredPlatform(channel);
  const hasEligible = restrictedCode
    ? accounts.some((a) => a.platform_code === restrictedCode)
    : accounts.length > 0;

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("channels.bind.title", { name: channel.name })}
      description={t("channels.bind.description")}
      wide
    >
      <form onSubmit={submit} className="flex flex-col gap-5">
        <AccountBinder
          channel={channel}
          accounts={accounts}
          platforms={platforms}
          linksByAccount={linksByAccount}
          selected={selected}
          prefs={prefs}
          onChange={setSelected}
          onPrefsChange={setPrefs}
          onNavigate={onClose}
        />
        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          {hasEligible && (
            <Button type="submit" disabled={busy}>
              {busy ? t("channels.bind.saving") : t("channels.bind.save")}
            </Button>
          )}
        </div>
      </form>
    </Modal>
  );
}
