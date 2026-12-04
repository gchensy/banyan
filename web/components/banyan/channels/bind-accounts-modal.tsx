"use client";

import { RiUserAddLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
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
import { channelDisplayName } from "./labels";

const MAX_LINK_BATCH = 50;

/**
 * Reusable platform-grouped checklist for choosing which local accounts belong to a browser-extension
 * channel (used in both the create wizard and the manage-accounts modal).
 */
export function AccountBinder({
  accounts,
  platforms,
  linksByAccount,
  channelId,
  selected,
  onChange,
  onNavigate,
}: {
  accounts: readonly Account[];
  platforms: readonly Platform[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  channelId: string;
  selected: ReadonlySet<string>;
  onChange: (next: Set<string>) => void;
  onNavigate?: () => void;
}) {
  const { t, locale } = useI18n();

  const groups = useMemo(() => {
    const byCode = new Map<string, Account[]>();
    for (const account of accounts) {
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
  }, [accounts, platforms]);

  if (accounts.length === 0) {
    const toAccounts = appLink("/accounts");
    return (
      <EmptyState
        icon={RiUserAddLine}
        title={t("channels.bind.noAccountsTitle")}
        body={t("channels.bind.noAccountsBody")}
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

  return (
    <div className="flex flex-col gap-3">
      {groups.map((group) => (
        <fieldset
          key={group.code}
          className="flex flex-col gap-2 rounded-2xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default"
        >
          <legend className="mb-1 flex items-center gap-2 text-body-medium text-text-primary">
            <PlatformMark code={group.code} platform={group.platform} size="sm" />
            {platformName(group.platform, group.code, locale)}
          </legend>
          {group.accounts.map((account) => {
            const links = linksByAccount.get(account.id) ?? [];
            const defaultLink = links.find((l) => l.is_default_publish);
            const otherCount = links.filter((l) => l.channel.id !== channelId).length;
            const checked = selected.has(account.id);
            return (
              <div
                key={account.id}
                className="flex items-start justify-between gap-3 rounded-xl bg-background-primary-default px-3 py-2 shadow-xs dark:bg-background-secondary-default"
              >
                <Checkbox isSelected={checked} onChange={(on) => toggle(account.id, on)} className="min-w-0 flex-1 items-start">
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate text-body-medium text-text-primary">{account.display_name}</span>
                      {account.handle && (
                        <span className="truncate text-caption-1-regular text-text-tertiary">
                          @{account.handle.replace(/^@/, "")}
                        </span>
                      )}
                      {account.status !== "active" && (
                        <Chip variant="caption" color={account.status === "disabled" ? "neutral" : "yellow"}>
                          {t(`accounts.status.${account.status}`)}
                        </Chip>
                      )}
                    </span>
                    <span className="text-caption-1-regular text-text-tertiary">
                      {[
                        defaultLink
                          ? t("channels.bind.currentDefault", { channel: channelDisplayName(defaultLink.channel, t) })
                          : t("channels.bind.manualDefault"),
                        otherCount > 0 ? t("channels.bind.otherChannelCount", { count: otherCount }) : "",
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  </span>
                </Checkbox>
              </div>
            );
          })}
        </fieldset>
      ))}
    </div>
  );
}

/** Link accounts to an extension channel in batches of at most 50 (backend MAX_LINKS). */
export async function linkAccountIds(channelId: string, accountIds: readonly string[]): Promise<void> {
  for (let i = 0; i < accountIds.length; i += MAX_LINK_BATCH) {
    const batch = accountIds.slice(i, i + MAX_LINK_BATCH);
    await api(`/channels/${encodeURIComponent(channelId)}/accounts`, {
      method: "POST",
      body: { account_ids: batch },
    });
  }
}

/** Modal for binding and unbinding local accounts on an existing browser-extension channel. */
export function BindAccountsModal({
  channel,
  accounts,
  platforms,
  linksByAccount,
  boundAccountIds,
  onClose,
}: {
  channel: Channel;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  boundAccountIds: ReadonlySet<string>;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [selected, setSelected] = useState<Set<string>>(() => new Set(boundAccountIds));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toAdd = [...selected].filter((id) => !boundAccountIds.has(id));
  const toRemove = [...boundAccountIds].filter((id) => !selected.has(id));
  const dirty = toAdd.length > 0 || toRemove.length > 0;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!dirty) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (toAdd.length > 0) await linkAccountIds(channel.id, toAdd);
      for (const accountId of toRemove) {
        await api(`/accounts/${encodeURIComponent(accountId)}/channels/${encodeURIComponent(channel.id)}`, {
          method: "DELETE",
        });
      }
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
          accounts={accounts}
          platforms={platforms}
          linksByAccount={linksByAccount}
          channelId={channel.id}
          selected={selected}
          onChange={setSelected}
          onNavigate={onClose}
        />
        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          {accounts.length > 0 && (
            <Button type="submit" disabled={busy}>
              {busy ? t("channels.bind.saving") : t("channels.bind.save")}
            </Button>
          )}
        </div>
      </form>
    </Modal>
  );
}
