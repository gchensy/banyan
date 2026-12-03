"use client";

import {
  RiAddLine,
  RiDeleteBinLine,
  RiExternalLinkLine,
  RiMore2Fill,
  RiPauseCircleLine,
  RiPencilLine,
  RiPlayCircleLine,
  RiStarLine,
  RiUserAddLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Avatar } from "@/components/base/avatar/avatar";
import { Badge } from "@/components/base/badges/badge";
import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Dropdown, DropdownDivider, DropdownItem, DropdownPopover, DropdownTrigger } from "@/components/base/dropdown/dropdown";
import { MENU_ITEM, MENU_ITEM_INTERACTIVE } from "@/components/base/dropdown/menu-styles";
import { api, errorMessage } from "@/lib/api";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { keys, platformName, useAccounts, usePlatforms, type Account, type Platform } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AccountForm } from "../account-form";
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

/** `/accounts`: every account, grouped by platform in registry order (docs/04, docs/10 §3). */
export function AccountsScreen() {
  const { t } = useI18n();
  const accounts = useAccounts();
  const platforms = usePlatforms();
  const [editing, setEditing] = useState<Account | "new" | null>(null);
  const [deleting, setDeleting] = useState<Account | null>(null);
  const client = useQueryClient();
  const notify = useNotice();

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

  const addButton = (
    // The form's platform list comes from the registry, so it opens once that has loaded.
    <Button size="small" leadingIcon={RiAddLine} disabled={!platforms.data} onClick={() => setEditing("new")}>
      {t("accounts.add")}
    </Button>
  );

  return (
    <>
      <PageHeader title={t("accounts.title")} subtitle={t("accounts.subtitle")} actions={addButton} />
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
            onEdit={setEditing}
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
  onEdit,
  onDelete,
}: {
  code: string;
  platform: Platform | undefined;
  accounts: Account[];
  onEdit: (account: Account) => void;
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
          <AccountRow key={account.id} account={account} onEdit={onEdit} onDelete={onDelete} />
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
  onEdit,
  onDelete,
}: {
  account: Account;
  onEdit: (account: Account) => void;
  onDelete: (account: Account) => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [menuOpen, setMenuOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = STATUS[account.status];
  const disabled = account.status === "disabled";

  async function patch(body: Record<string, unknown>, done: MessageKey) {
    setMenuOpen(false);
    setError(null);
    try {
      await api(`/accounts/${account.id}`, { method: "PATCH", body });
      await client.invalidateQueries({ queryKey: keys.accounts });
      notify(t(done));
    } catch (err) {
      setError(errorMessage(err, t));
    }
  }

  return (
    <li
      className={cx(
        "flex flex-col gap-2 rounded-xl bg-background-primary-default px-3 py-3 shadow-xs dark:bg-background-tertiary-default",
        disabled && "opacity-70",
      )}
    >
      <div className="flex items-start gap-3">
        <Avatar
          size="lg"
          src={account.avatar_url ?? undefined}
          initials={Array.from(account.display_name)[0]?.toUpperCase()}
        />
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="truncate text-body-semibold text-text-primary">{account.display_name}</span>
            {account.handle && <span className="truncate text-body-2-regular text-text-tertiary">@{account.handle.replace(/^@/, "")}</span>}
            {account.is_default && (
              <Chip variant="caption" color="blue">
                {t("accounts.default")}
              </Chip>
            )}
            <Chip variant="caption" color={status.color}>
              {t(status.label)}
            </Chip>
          </div>
          {account.positioning ? (
            <p className="line-clamp-2 text-body-2-regular text-text-secondary">{account.positioning}</p>
          ) : (
            <p className="text-body-2-regular text-text-tertiary">{t("accounts.noPositioning")}</p>
          )}
          {account.cadence && (
            <p className="text-caption-1-regular text-text-tertiary">
              {t("fields.cadence")} · {account.cadence}
            </p>
          )}
        </div>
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
                onEdit(account);
              }}
            >
              <RiPencilLine className="size-5 text-foreground-icon-secondary" aria-hidden />
              {t("accounts.edit")}
            </DropdownItem>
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
      {error && (
        <p role="alert" className="text-caption-1-medium text-text-error-primary">
          {error}
        </p>
      )}
    </li>
  );
}
