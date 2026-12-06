"use client";

import {
  RiAddLine,
  RiCheckboxCircleLine,
  RiCloseCircleLine,
  RiCloseLine,
  RiDeleteBinLine,
  RiFileList3Line,
  RiFilterOffLine,
  RiHistoryLine,
  RiKey2Line,
  RiMore2Fill,
  RiPencilLine,
  RiRefreshLine,
  RiSendPlaneLine,
  RiShieldKeyholeLine,
  RiWebhookLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import {
  Dropdown,
  DropdownDivider,
  DropdownItem,
  DropdownPopover,
  DropdownTrigger,
} from "@/components/base/dropdown/dropdown";
import { Pagination } from "@/components/base/pagination/pagination";
import { Switch } from "@/components/base/switch/switch";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  useWebhooks,
  WEBHOOK_EVENTS,
  type Webhook,
  type WebhookCreated,
  type WebhookDelivery,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AdminOnly } from "../admin-only";
import { navigate } from "../link";
import { PageHeader, Panel } from "../page";
import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";
import { DeliveriesDrawer } from "../webhooks/deliveries-drawer";
import { webhookErrorMessage, webhookEventMeta } from "../webhooks/labels";
import { RotateSecretModal } from "../webhooks/rotate-secret-modal";
import { SecretRevealModal } from "../webhooks/secret-reveal-modal";
import { SignatureReference } from "../webhooks/signature-reference";
import { WebhookFormModal } from "../webhooks/webhook-form-modal";

const PAGE_SIZE = 20;

type StatusFilter = "all" | "enabled" | "disabled";

interface RevealedSecret {
  name: string;
  secret: string;
  reason: "created" | "rotated";
}

/**
 * `/settings/webhooks`: instance-wide outbound webhook management (docs/09 §6, admins only).
 * Supports CRUD, live enable/disable toggles, one-time secret reveal on create/rotate, test
 * delivery triggering, and paginated delivery history inspection.
 */
export function WebhooksScreen() {
  return (
    <AdminOnly>
      <Webhooks />
    </AdminOnly>
  );
}

function Webhooks() {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const results = useRef<HTMLDivElement>(null);

  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [paging, setPaging] = useState({ statusFilter, page: 1 });
  const page = paging.statusFilter === statusFilter ? paging.page : 1;

  const enabledParam = statusFilter === "all" ? null : statusFilter === "enabled";
  const webhooks = useWebhooks({
    enabled: enabledParam,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  });

  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Webhook | null>(null);
  const [rotating, setRotating] = useState<Webhook | null>(null);
  const [revealed, setRevealed] = useState<RevealedSecret | null>(null);
  const [deliveriesFor, setDeliveriesFor] = useState<Webhook | null>(null);
  const [deleting, setDeleting] = useState<Webhook | null>(null);

  const total = webhooks.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtered = statusFilter !== "all";

  function handleSecretCreated(result: WebhookCreated, reason: "created" | "rotated") {
    setCreating(false);
    setRotating(null);
    setRevealed({ name: result.webhook.name, secret: result.secret, reason });
  }

  return (
    <>
      <PageHeader
        title={t("webhooks.title")}
        subtitle={t("webhooks.subtitle")}
        actions={
          <>
            <SelectField
              size="sm"
              className="w-36"
              aria-label={t("webhooks.filter.label")}
              value={statusFilter}
              onChange={(value) => setStatusFilter(value as StatusFilter)}
              options={[
                { id: "all", label: t("webhooks.filter.all") },
                { id: "enabled", label: t("webhooks.filter.enabled") },
                { id: "disabled", label: t("webhooks.filter.disabled") },
              ]}
            />
            <Button
              variant="secondary"
              size="small"
              leadingIcon={RiRefreshLine}
              disabled={webhooks.isFetching}
              onClick={() => void webhooks.refetch()}
            >
              {t("webhooks.refresh")}
            </Button>
            <Button size="small" leadingIcon={RiAddLine} onClick={() => setCreating(true)}>
              {t("webhooks.create")}
            </Button>
          </>
        }
      />

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div ref={results} className="flex min-w-0 scroll-mt-3 flex-col gap-3">
          {webhooks.isPending ? (
            <>
              <Skeleton className="h-[180px]" />
              <Skeleton className="h-[180px]" />
            </>
          ) : webhooks.isError ? (
            <ErrorState error={webhooks.error} onRetry={() => void webhooks.refetch()} />
          ) : webhooks.data.items.length === 0 ? (
            <EmptyState
              icon={filtered ? RiFilterOffLine : RiWebhookLine}
              title={filtered ? t("webhooks.noMatch") : t("webhooks.emptyTitle")}
              body={filtered ? undefined : t("webhooks.emptyBody")}
              action={
                filtered ? (
                  <Button variant="secondary" size="small" onClick={() => setStatusFilter("all")}>
                    {t("materials.clearFilters")}
                  </Button>
                ) : (
                  <Button size="small" leadingIcon={RiAddLine} onClick={() => setCreating(true)}>
                    {t("webhooks.create")}
                  </Button>
                )
              }
            />
          ) : (
            <>
              <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
                {t("webhooks.count", { count: total })}
              </span>
              <ul className={cx("flex flex-col gap-3", webhooks.isPlaceholderData && "opacity-60 transition-opacity")}>
                {webhooks.data.items.map((webhook) => (
                  <WebhookCard
                    key={webhook.id}
                    webhook={webhook}
                    onEdit={() => setEditing(webhook)}
                    onDeliveries={() => setDeliveriesFor(webhook)}
                    onRotateSecret={() => setRotating(webhook)}
                    onDelete={() => setDeleting(webhook)}
                    onToggled={() => {
                      if (filtered && webhooks.data.items.length === 1 && page > 1) {
                        setPaging({ statusFilter, page: page - 1 });
                      }
                    }}
                  />
                ))}
              </ul>
              {totalPages > 1 && (
                <Pagination
                  page={page}
                  totalPages={totalPages}
                  onChange={(next) => {
                    setPaging({ statusFilter, page: next });
                    results.current?.scrollIntoView({ block: "start", behavior: "smooth" });
                  }}
                  previousLabel={t("common.previous")}
                  nextLabel={t("common.next")}
                  aria-label={t("common.pagination")}
                  className="justify-center pt-1"
                />
              )}
            </>
          )}
        </div>

        <Panel title={t("webhooks.about.title")}>
          <div className="flex flex-col gap-3 text-body-2-regular text-text-secondary">
            <p>{t("webhooks.about.payload")}</p>
            <p>{t("webhooks.about.retry")}</p>
            <p>{t("webhooks.about.testNote")}</p>
            <SignatureReference compact className="mt-1 bg-background-primary-default dark:bg-background-tertiary-default" />
          </div>
        </Panel>
      </div>

      {creating && (
        <WebhookFormModal
          onClose={() => setCreating(false)}
          onCreated={(result) => handleSecretCreated(result, "created")}
        />
      )}

      {editing && <WebhookFormModal webhook={editing} onClose={() => setEditing(null)} />}

      {rotating && (
        <RotateSecretModal
          webhook={rotating}
          onClose={() => setRotating(null)}
          onRotated={(result) => handleSecretCreated(result, "rotated")}
        />
      )}

      {revealed && (
        <SecretRevealModal
          webhookName={revealed.name}
          secret={revealed.secret}
          reason={revealed.reason}
          onClose={() => setRevealed(null)}
        />
      )}

      {deliveriesFor && (
        <DeliveriesDrawer
          key={deliveriesFor.id}
          webhook={deliveriesFor}
          onClose={() => setDeliveriesFor(null)}
        />
      )}

      {deleting && (
        <ConfirmDelete
          isOpen
          onClose={() => setDeleting(null)}
          title={t("webhooks.delete.title", { name: deleting.name })}
          description={t("webhooks.delete.body")}
          confirmLabel={t("webhooks.actions.delete")}
          onConfirm={async () => {
            const targetId = deleting.id;
            await api(`/webhooks/${encodeURIComponent(targetId)}`, { method: "DELETE" });
            if (deliveriesFor?.id === targetId) setDeliveriesFor(null);
            if (webhooks.data && webhooks.data.items.length === 1 && page > 1) {
              setPaging({ statusFilter, page: page - 1 });
            }
            await client.invalidateQueries({ queryKey: keys.webhooksAll });
            notify(t("webhooks.delete.deleted"));
          }}
        />
      )}
    </>
  );
}

function WebhookCard({
  webhook,
  onEdit,
  onDeliveries,
  onRotateSecret,
  onDelete,
  onToggled,
}: {
  webhook: Webhook;
  onEdit: () => void;
  onDeliveries: () => void;
  onRotateSecret: () => void;
  onDelete: () => void;
  onToggled: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [menuOpen, setMenuOpen] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastTest, setLastTest] = useState<WebhookDelivery | null>(null);

  const orderedEvents = [
    ...WEBHOOK_EVENTS.filter((event) => webhook.events.includes(event)),
    ...webhook.events.filter((event) => !WEBHOOK_EVENTS.includes(event)),
  ];

  async function toggleEnabled(next: boolean) {
    setToggling(true);
    setError(null);
    try {
      await api<Webhook>(`/webhooks/${encodeURIComponent(webhook.id)}`, {
        method: "PATCH",
        body: { enabled: next },
      });
      await client.invalidateQueries({ queryKey: keys.webhooksAll });
      onToggled();
      notify(t(next ? "webhooks.toggle.enabledToast" : "webhooks.toggle.disabledToast", { name: webhook.name }));
    } catch (err) {
      setError(webhookErrorMessage(err, t));
    } finally {
      setToggling(false);
    }
  }

  async function sendTest() {
    setTesting(true);
    setError(null);
    try {
      const delivery = await api<WebhookDelivery>(`/webhooks/${encodeURIComponent(webhook.id)}/test`, {
        method: "POST",
      });
      setLastTest(delivery);
      await client.invalidateQueries({ queryKey: keys.webhookDeliveriesAll(webhook.id) });
      if (delivery.success) {
        notify(
          delivery.status_code !== null
            ? t("webhooks.test.successToast", { status: delivery.status_code, ms: delivery.duration_ms ?? 0 })
            : t("webhooks.test.successToastNoStatus", { ms: delivery.duration_ms ?? 0 }),
        );
      } else {
        const detail =
          delivery.error ||
          (delivery.status_code !== null
            ? t("webhooks.deliveries.httpStatus", { code: delivery.status_code })
            : t("webhooks.test.failedGeneric"));
        notify(t("webhooks.test.failedToast", { detail }), "info");
      }
    } catch (err) {
      setError(webhookErrorMessage(err, t));
    } finally {
      setTesting(false);
    }
  }

  const timestamps = [
    t("webhooks.meta.createdAt", { time: formatDateTime(webhook.created_at, locale) }),
    t("webhooks.meta.updatedAt", { time: formatDateTime(webhook.updated_at, locale) }),
  ];

  const failedDetail = lastTest
    ? lastTest.error ||
      (lastTest.status_code !== null
        ? t("webhooks.deliveries.httpStatus", { code: lastTest.status_code })
        : t("webhooks.test.failedGeneric"))
    : "";

  return (
    <li
      className={cx(
        "flex flex-col gap-3.5 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-secondary-default",
        !webhook.enabled && "opacity-75",
      )}
    >
      <div className="flex flex-wrap items-start gap-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-background-secondary-default dark:bg-background-tertiary-default">
          <RiWebhookLine className="size-5 text-foreground-icon-secondary" aria-hidden />
        </span>

        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <h2 className="truncate text-headline-semibold text-text-primary">{webhook.name}</h2>
            <Chip variant="caption" color={webhook.enabled ? "lime" : "neutral"}>
              {t(webhook.enabled ? "webhooks.status.enabled" : "webhooks.status.disabled")}
            </Chip>
            <Chip variant="caption" color={webhook.has_secret ? "soft" : "orange"} className="gap-1">
              <RiShieldKeyholeLine className="size-3.5 shrink-0" aria-hidden />
              {t(webhook.has_secret ? "webhooks.secretStatus.configured" : "webhooks.secretStatus.missing")}
            </Chip>
          </div>

          <code
            aria-label={t("webhooks.meta.urlLabel")}
            className="font-mono text-body-2-regular break-all text-text-secondary"
            dir="ltr"
          >
            {webhook.url}
          </code>

          <div role="group" aria-label={t("webhooks.meta.eventsLabel")} className="flex flex-wrap gap-1 pt-0.5">
            {orderedEvents.map((event) => {
              const meta = webhookEventMeta(event);
              return (
                <Chip key={event} variant="caption" color={meta?.color ?? "soft"}>
                  {meta ? t(meta.label) : event}
                </Chip>
              );
            })}
          </div>

          <p className="text-caption-1-regular text-text-tertiary">{timestamps.join(" · ")}</p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Switch
            size="sm"
            isSelected={webhook.enabled}
            isDisabled={toggling}
            aria-label={t("webhooks.toggle.aria", { name: webhook.name })}
            onChange={(next) => void toggleEnabled(next)}
          >
            {t("webhooks.toggle.label")}
          </Switch>
        </div>
      </div>

      {lastTest && (
        <div
          role="status"
          className={cx(
            "flex flex-wrap items-center justify-between gap-2 rounded-xl px-3 py-2 text-body-2-medium",
            lastTest.success
              ? "bg-status-lime-background text-status-lime-text"
              : "bg-status-rose-background text-status-rose-text",
          )}
        >
          <span className="flex min-w-0 flex-1 items-start gap-2 break-words">
            {lastTest.success ? (
              <RiCheckboxCircleLine className="mt-0.5 size-4 shrink-0" aria-hidden />
            ) : (
              <RiCloseCircleLine className="mt-0.5 size-4 shrink-0" aria-hidden />
            )}
            <span>
              {lastTest.success
                ? lastTest.status_code !== null
                  ? t("webhooks.test.inlineSuccess", { status: lastTest.status_code, ms: lastTest.duration_ms ?? 0 })
                  : t("webhooks.test.inlineSuccessNoStatus", { ms: lastTest.duration_ms ?? 0 })
                : t("webhooks.test.inlineFailed", { detail: failedDetail })}
            </span>
          </span>
          <div className="flex shrink-0 items-center gap-1">
            <Button variant="ghost" size="xs" onClick={onDeliveries}>
              {t("webhooks.test.viewDeliveries")}
            </Button>
            <button
              type="button"
              aria-label={t("webhooks.test.dismiss")}
              className="rounded-md p-1 opacity-75 outline-none hover:opacity-100 focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              onClick={() => setLastTest(null)}
            >
              <RiCloseLine className="size-4" aria-hidden />
            </button>
          </div>
        </div>
      )}

      <FormError message={error} />

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="small"
            leadingIcon={RiSendPlaneLine}
            disabled={testing}
            onClick={() => void sendTest()}
          >
            {testing ? t("webhooks.actions.testing") : t("webhooks.actions.test")}
          </Button>
          <Button variant="secondary" size="small" leadingIcon={RiHistoryLine} onClick={onDeliveries}>
            {t("webhooks.actions.deliveries")}
          </Button>
          <Button variant="secondary" size="small" leadingIcon={RiPencilLine} onClick={onEdit}>
            {t("webhooks.actions.edit")}
          </Button>
        </div>

        <Dropdown isOpen={menuOpen} onOpenChange={setMenuOpen}>
          <DropdownTrigger
            aria-label={t("webhooks.actions.menu", { name: webhook.name })}
            className="inline-flex size-8 shrink-0 items-center justify-center rounded-2lg border border-border-button-default bg-background-primary-default text-foreground-icon-primary shadow-xs hover:bg-background-primary-hover"
          >
            <RiMore2Fill className="size-4" aria-hidden />
          </DropdownTrigger>
          <DropdownPopover aria-label={t("webhooks.actions.menu", { name: webhook.name })} placement="bottom end">
            <DropdownItem
              onSelect={() => {
                setMenuOpen(false);
                onRotateSecret();
              }}
            >
              <RiKey2Line className="size-5 text-foreground-icon-secondary" aria-hidden />
              {t("webhooks.actions.rotateSecret")}
            </DropdownItem>
            <DropdownItem
              onSelect={() => {
                setMenuOpen(false);
                navigate(`/admin/audit?target_type=webhook&target_id=${encodeURIComponent(webhook.id)}`);
              }}
            >
              <RiFileList3Line className="size-5 text-foreground-icon-secondary" aria-hidden />
              {t("webhooks.actions.audit")}
            </DropdownItem>
            <DropdownDivider />
            <DropdownItem
              onSelect={() => {
                setMenuOpen(false);
                onDelete();
              }}
              className="text-text-destructive"
            >
              <RiDeleteBinLine className="size-5" aria-hidden />
              {t("webhooks.actions.delete")}
            </DropdownItem>
          </DropdownPopover>
        </Dropdown>
      </div>
    </li>
  );
}
