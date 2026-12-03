"use client";

import {
  RiCheckLine,
  RiCloseLine,
  RiFilterOffLine,
  RiHistoryLine,
  RiMore2Fill,
  RiPauseCircleLine,
  RiPlayCircleLine,
  RiShieldUserLine,
  RiTeamLine,
  RiUserAddLine,
  RiUserLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { Avatar } from "@/components/base/avatar/avatar";
import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Dropdown, DropdownDivider, DropdownItem, DropdownPopover, DropdownTrigger } from "@/components/base/dropdown/dropdown";
import { Pagination } from "@/components/base/pagination/pagination";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { api, errorMessage } from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { keys, usePendingUsers, useSetupState, USER_STATUSES, useUsers, type User, type UserStatus } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AdminOnly } from "../admin-only";
import { useCurrentUser } from "../auth";
import { navigate } from "../link";
import { PageHeader } from "../page";
import { USER_STATUS } from "../settings/labels";
import { UserForm } from "../settings/user-form";
import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 20;
const ALL = "all";

interface Change {
  user: User;
  body: { role?: User["role"]; status?: UserStatus };
  done: MessageKey;
}

/** A change that needs a second look before it is sent; the rest go straight through. */
interface Pending extends Change {
  title: MessageKey;
  description: MessageKey;
  confirm: MessageKey;
  grant: boolean;
}

/** `/admin/users`: approve sign-ups, change roles, disable and re-enable (docs/09 §2, admins only). */
export function UsersScreen() {
  return (
    <AdminOnly>
      <Users />
    </AdminOnly>
  );
}

function Users() {
  const { t } = useI18n();
  const me = useCurrentUser();
  const client = useQueryClient();
  const notify = useNotice();
  const results = useRef<HTMLDivElement>(null);
  const setup = useSetupState();
  const pending = usePendingUsers(true, { fresh: true });
  const [status, setStatus] = useState<UserStatus | null>(null);
  const [paging, setPaging] = useState({ status, page: 1 });
  const page = paging.status === status ? paging.page : 1;
  const users = useUsers({ status, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE });
  const [adding, setAdding] = useState(false);
  const [confirming, setConfirming] = useState<Pending | null>(null);
  const [error, setError] = useState<string | null>(null);
  const total = users.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  /** Send a change; a refusal (the last active administrator, say) is thrown for the caller to show. */
  async function apply({ user, body, done }: Change) {
    await api(`/users/${user.id}`, { method: "PATCH", body });
    await client.invalidateQueries({ queryKey: keys.usersAll });
    notify(t(done, { name: user.display_name || user.username }));
    if (user.id === me.user.id) {
      // Stepping down from administrator: this screen is no longer yours.
      await client.refetchQueries({ queryKey: keys.me });
      navigate("/", { replace: true });
    }
  }

  async function change(next: Change) {
    setError(null);
    try {
      await apply(next);
    } catch (err) {
      setError(errorMessage(err, t));
    }
  }

  function ask(user: User, action: "approve" | "reject" | "disable" | "enable" | "promote" | "demote") {
    const self = user.id === me.user.id;
    switch (action) {
      case "approve":
        return void change({ user, body: { status: "active" }, done: "users.approved" });
      case "enable":
        return void change({ user, body: { status: "active" }, done: "users.enabled" });
      case "reject":
        return setConfirming({
          user,
          body: { status: "disabled" },
          done: "users.rejected",
          title: "users.confirm.rejectTitle",
          description: "users.confirm.rejectBody",
          confirm: "users.reject",
          grant: false,
        });
      case "disable":
        return setConfirming({
          user,
          body: { status: "disabled" },
          done: "users.disabled",
          title: "users.confirm.disableTitle",
          description: "users.confirm.disableBody",
          confirm: "users.disable",
          grant: false,
        });
      case "promote":
        return setConfirming({
          user,
          body: { role: "admin" },
          done: "users.promoted",
          title: "users.confirm.promoteTitle",
          description: "users.confirm.promoteBody",
          confirm: "users.promote",
          grant: true,
        });
      case "demote":
        return setConfirming({
          user,
          body: { role: "member" },
          done: "users.demoted",
          title: self ? "users.confirm.demoteSelfTitle" : "users.confirm.demoteTitle",
          description: self ? "users.confirm.demoteSelfBody" : "users.confirm.demoteBody",
          confirm: "users.demote",
          grant: false,
        });
    }
  }

  const mode = setup.data?.signup_mode;
  return (
    <>
      <PageHeader
        title={t("users.title")}
        subtitle={
          <>
            {t("users.subtitle")}
            {mode && <span className="block text-caption-1-regular text-text-tertiary">{t(`users.signupMode.${mode}`)}</span>}
          </>
        }
        actions={
          <>
            <SelectField
              size="sm"
              className="w-36"
              value={status ?? ALL}
              onChange={(value) => setStatus(value === ALL ? null : (value as UserStatus))}
              options={[
                { id: ALL, label: t("users.allStatuses") },
                ...USER_STATUSES.map((id) => ({ id, label: t(USER_STATUS[id].label) })),
              ]}
            />
            <Button size="small" leadingIcon={RiUserAddLine} onClick={() => setAdding(true)}>
              {t("users.add")}
            </Button>
          </>
        }
      />
      {Boolean(pending.data) && status !== "pending" && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-status-yellow-background px-4 py-3">
          <p className="text-body-2-medium text-status-yellow-text">{t("users.pendingCallout", { count: pending.data ?? 0 })}</p>
          <Button variant="secondary" size="small" onClick={() => setStatus("pending")}>
            {t("users.showPending")}
          </Button>
        </div>
      )}
      <FormError message={error} />
      {users.isPending ? (
        <Skeleton className="h-[320px]" />
      ) : users.isError ? (
        <ErrorState error={users.error} onRetry={() => void users.refetch()} />
      ) : users.data.items.length === 0 ? (
        <EmptyState
          icon={status ? RiFilterOffLine : RiTeamLine}
          title={status === "pending" ? t("users.noPending") : t("users.noMatch")}
          action={
            status ? (
              <Button variant="secondary" size="small" onClick={() => setStatus(null)}>
                {t("materials.clearFilters")}
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div ref={results} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("users.count", { count: total })}
          </span>
          <div
            className={cx(
              "overflow-hidden rounded-2xl bg-background-primary-default shadow-xs dark:bg-background-secondary-default",
              users.isPlaceholderData && "opacity-60 transition-opacity",
            )}
          >
            <Table aria-label={t("users.title")} size="sm">
              <TableHeader>
                <TableColumn isRowHeader>{t("users.columns.user")}</TableColumn>
                <TableColumn>{t("users.columns.role")}</TableColumn>
                <TableColumn>{t("users.columns.status")}</TableColumn>
                <TableColumn>{t("users.columns.joined")}</TableColumn>
                <TableColumn>
                  <span className="sr-only">{t("users.columns.actions")}</span>
                </TableColumn>
              </TableHeader>
              <TableBody>
                {users.data.items.map((user) => (
                  <UserRow key={user.id} user={user} self={user.id === me.user.id} onAction={(action) => ask(user, action)} />
                ))}
              </TableBody>
            </Table>
          </div>
          {totalPages > 1 && (
            <Pagination
              page={page}
              totalPages={totalPages}
              onChange={(next) => {
                setPaging({ status, page: next });
                results.current?.scrollIntoView({ block: "start", behavior: "smooth" });
              }}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="justify-center"
            />
          )}
        </div>
      )}

      {adding && <UserForm onClose={() => setAdding(false)} />}
      <ConfirmDelete
        isOpen={confirming !== null}
        onClose={() => setConfirming(null)}
        title={confirming ? t(confirming.title, { name: confirming.user.display_name || confirming.user.username }) : ""}
        description={confirming ? t(confirming.description) : ""}
        confirmLabel={confirming ? t(confirming.confirm) : ""}
        icon={confirming?.grant ? RiShieldUserLine : confirming?.body.role ? RiUserLine : RiPauseCircleLine}
        variant={confirming?.grant ? "primary" : "danger"}
        onConfirm={async () => {
          if (confirming) await apply(confirming);
        }}
      />
    </>
  );
}

type UserAction = "approve" | "reject" | "disable" | "enable" | "promote" | "demote";

function UserRow({ user, self, onAction }: { user: User; self: boolean; onAction: (action: UserAction) => void }) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const name = user.display_name || user.username;
  const status = USER_STATUS[user.status];
  const pick = (action: UserAction) => () => {
    setOpen(false);
    onAction(action);
  };
  return (
    <TableRow id={user.id}>
      <TableCell>
        <span className="flex min-w-0 items-center gap-2.5">
          <Avatar size="md" initials={Array.from(name)[0]?.toUpperCase()} />
          <span className="flex min-w-0 flex-col">
            <span className="flex items-center gap-1.5">
              <span className="truncate text-body-medium text-text-primary">{name}</span>
              {self && (
                <Chip variant="caption" color="blue">
                  {t("users.you")}
                </Chip>
              )}
            </span>
            <span className="truncate text-caption-1-regular text-text-tertiary">
              @{user.username} · {user.email}
            </span>
          </span>
        </span>
      </TableCell>
      <TableCell>
        <span className="text-body-2-regular text-text-secondary">
          {user.role === "admin" ? t("auth.roleAdmin") : t("auth.roleMember")}
        </span>
      </TableCell>
      <TableCell>
        <Chip variant="caption" color={status.color}>
          {t(status.label)}
        </Chip>
      </TableCell>
      <TableCell>
        <span className="whitespace-nowrap text-body-2-regular text-text-tertiary">{formatDate(user.created_at, locale)}</span>
      </TableCell>
      <TableCell>
        <span className="flex items-center justify-end gap-2">
          {user.status === "pending" && (
            <Button size="small" leadingIcon={RiCheckLine} onClick={() => onAction("approve")}>
              {t("users.approve")}
            </Button>
          )}
          <Dropdown isOpen={open} onOpenChange={setOpen}>
            <DropdownTrigger
              aria-label={t("users.actions", { name })}
              className="inline-flex size-8 shrink-0 items-center justify-center rounded-2lg border border-border-button-default bg-background-primary-default text-foreground-icon-primary shadow-xs hover:bg-background-primary-hover"
            >
              <RiMore2Fill className="size-4" aria-hidden />
            </DropdownTrigger>
            <DropdownPopover aria-label={t("users.actions", { name })} placement="bottom end">
              {user.status === "pending" && (
                <DropdownItem onSelect={pick("reject")} className="text-text-destructive">
                  <RiCloseLine className="size-5" aria-hidden />
                  {t("users.reject")}
                </DropdownItem>
              )}
              {user.status === "active" &&
                (user.role === "admin" ? (
                  <DropdownItem onSelect={pick("demote")}>
                    <RiUserLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                    {t("users.demote")}
                  </DropdownItem>
                ) : (
                  <DropdownItem onSelect={pick("promote")}>
                    <RiShieldUserLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                    {t("users.promote")}
                  </DropdownItem>
                ))}
              {user.status === "disabled" && (
                <DropdownItem onSelect={pick("enable")}>
                  <RiPlayCircleLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                  {t("users.enable")}
                </DropdownItem>
              )}
              <DropdownItem
                onSelect={() => {
                  setOpen(false);
                  navigate(`/admin/audit?actor_id=${encodeURIComponent(user.id)}`);
                }}
              >
                <RiHistoryLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                {t("users.history")}
              </DropdownItem>
              {/* Disabling yourself would end this very session; someone else has to do it. */}
              {user.status === "active" && !self && (
                <>
                  <DropdownDivider />
                  <DropdownItem onSelect={pick("disable")} className="text-text-destructive">
                    <RiPauseCircleLine className="size-5" aria-hidden />
                    {t("users.disable")}
                  </DropdownItem>
                </>
              )}
            </DropdownPopover>
          </Dropdown>
        </span>
      </TableCell>
    </TableRow>
  );
}
