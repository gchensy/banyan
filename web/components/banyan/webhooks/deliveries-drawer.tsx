"use client";

import {
  RiArrowDownSLine,
  RiArrowUpSLine,
  RiCheckboxCircleLine,
  RiCloseCircleLine,
  RiCodeSSlashLine,
  RiFilterOffLine,
  RiHistoryLine,
  RiRefreshLine,
  RiSendPlaneLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Pagination } from "@/components/base/pagination/pagination";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  useWebhookDeliveries,
  type Webhook,
  type WebhookDelivery,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { CopyButton } from "../publish/copy-button";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";
import {
  WEBHOOK_ALL_DELIVERY_EVENTS,
  WEBHOOK_EVENT_META,
  webhookErrorMessage,
  webhookEventMeta,
} from "./labels";

const PAGE_SIZE = 20;
const ALL = "all";

type OutcomeFilter = "all" | "succeeded" | "failed";

/**
 * Slide-over delivery history for a single webhook (`GET /api/v1/webhooks/{id}/deliveries`).
 * Supports filtering by event and success outcome, pagination, sending a live test delivery,
 * and inspecting each attempt's formatted JSON payload.
 */
export function DeliveriesDrawer({ webhook, onClose }: { webhook: Webhook; onClose: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const listTop = useRef<HTMLDivElement>(null);

  const [eventFilter, setEventFilter] = useState<string | null>(null);
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>("all");
  const filterKey = `${eventFilter ?? ALL}:${outcomeFilter}`;
  const [paging, setPaging] = useState({ filterKey, page: 1 });
  const page = paging.filterKey === filterKey ? paging.page : 1;

  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);

  const successParam = outcomeFilter === "all" ? null : outcomeFilter === "succeeded";
  const deliveries = useWebhookDeliveries(webhook.id, {
    event: eventFilter,
    success: successParam,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  });

  const filtered = eventFilter !== null || outcomeFilter !== "all";
  const total = deliveries.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  async function sendTest() {
    setTesting(true);
    setTestError(null);
    try {
      const result = await api<WebhookDelivery>(`/webhooks/${encodeURIComponent(webhook.id)}/test`, {
        method: "POST",
      });
      await client.invalidateQueries({ queryKey: keys.webhookDeliveriesAll(webhook.id) });
      setPaging({ filterKey, page: 1 });
      if (result.success) {
        notify(
          result.status_code !== null
            ? t("webhooks.test.successToast", { status: result.status_code, ms: result.duration_ms ?? 0 })
            : t("webhooks.test.successToastNoStatus", { ms: result.duration_ms ?? 0 }),
        );
      } else {
        const detail =
          result.error ||
          (result.status_code !== null ? t("webhooks.deliveries.httpStatus", { code: result.status_code }) : t("webhooks.test.failedGeneric"));
        notify(t("webhooks.test.failedToast", { detail }), "info");
      }
    } catch (err) {
      setTestError(webhookErrorMessage(err, t));
    } finally {
      setTesting(false);
    }
  }

  function clearFilters() {
    setEventFilter(null);
    setOutcomeFilter("all");
  }

  return (
    <Drawer
      isOpen
      onClose={onClose}
      wide
      title={t("webhooks.deliveries.title", { name: webhook.name })}
      footer={
        <>
          <Button
            variant="secondary"
            size="small"
            leadingIcon={RiRefreshLine}
            disabled={deliveries.isFetching}
            onClick={() => void deliveries.refetch()}
          >
            {t("webhooks.refresh")}
          </Button>
          <Button size="small" leadingIcon={RiSendPlaneLine} disabled={testing} onClick={() => void sendTest()}>
            {testing ? t("webhooks.actions.testing") : t("webhooks.actions.test")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3">
        <code
          className="block rounded-xl bg-background-secondary-default px-3 py-2 font-mono text-caption-1-regular break-all text-text-secondary dark:bg-background-tertiary-default"
          dir="ltr"
        >
          {webhook.url}
        </code>

        <div className="flex flex-wrap items-end gap-2">
          <SelectField
            size="sm"
            className="w-56"
            label={t("webhooks.deliveries.filterEvent")}
            value={eventFilter ?? ALL}
            onChange={(value) => setEventFilter(value === ALL ? null : value)}
            options={[
              { id: ALL, label: t("webhooks.deliveries.allEvents") },
              ...WEBHOOK_ALL_DELIVERY_EVENTS.map((ev) => ({
                id: ev,
                label: `${t(WEBHOOK_EVENT_META[ev].label)} · ${ev}`,
              })),
            ]}
          />
          <SelectField
            size="sm"
            className="w-36"
            label={t("webhooks.deliveries.filterOutcome")}
            value={outcomeFilter}
            onChange={(value) => setOutcomeFilter(value as OutcomeFilter)}
            options={[
              { id: "all", label: t("webhooks.deliveries.allOutcomes") },
              { id: "succeeded", label: t("webhooks.deliveries.succeeded") },
              { id: "failed", label: t("webhooks.deliveries.failed") },
            ]}
          />
          {filtered && (
            <Button variant="ghost" size="small" leadingIcon={RiFilterOffLine} onClick={clearFilters}>
              {t("materials.clearFilters")}
            </Button>
          )}
        </div>

        <FormError message={testError} />
      </div>

      <div ref={listTop} className="flex scroll-mt-3 flex-col gap-3">
        {deliveries.isPending ? (
          <>
            <Skeleton className="h-[112px]" />
            <Skeleton className="h-[112px]" />
            <Skeleton className="h-[112px]" />
          </>
        ) : deliveries.isError ? (
          <ErrorState error={deliveries.error} onRetry={() => void deliveries.refetch()} />
        ) : deliveries.data.items.length === 0 ? (
          <EmptyState
            icon={filtered ? RiFilterOffLine : RiHistoryLine}
            title={filtered ? t("webhooks.deliveries.noMatch") : t("webhooks.deliveries.emptyTitle")}
            body={filtered ? undefined : t("webhooks.deliveries.emptyBody")}
            action={
              filtered ? (
                <Button variant="secondary" size="small" onClick={clearFilters}>
                  {t("materials.clearFilters")}
                </Button>
              ) : (
                <Button size="small" leadingIcon={RiSendPlaneLine} disabled={testing} onClick={() => void sendTest()}>
                  {testing ? t("webhooks.actions.testing") : t("webhooks.actions.test")}
                </Button>
              )
            }
          />
        ) : (
          <>
            <span className="text-caption-1-medium text-text-tertiary" aria-live="polite">
              {t("webhooks.deliveries.count", { count: total })}
            </span>
            <ul className={cx("flex flex-col gap-2.5", deliveries.isPlaceholderData && "opacity-60 transition-opacity")}>
              {deliveries.data.items.map((delivery) => (
                <DeliveryRow key={delivery.id} delivery={delivery} />
              ))}
            </ul>
            {totalPages > 1 && (
              <Pagination
                page={page}
                totalPages={totalPages}
                onChange={(next) => {
                  setPaging({ filterKey, page: next });
                  listTop.current?.scrollIntoView({ block: "start", behavior: "smooth" });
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
    </Drawer>
  );
}

function DeliveryRow({ delivery }: { delivery: WebhookDelivery }) {
  const { t, locale } = useI18n();
  const [expanded, setExpanded] = useState(false);

  const meta = webhookEventMeta(delivery.event);
  const formattedPayload = expanded ? JSON.stringify(delivery.payload, null, 2) : null;

  return (
    <li className="flex flex-col gap-2.5 rounded-2xl border border-separator-border bg-background-secondary-default p-3.5 dark:bg-background-tertiary-default">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip variant="caption" color={delivery.success ? "lime" : "rose"} className="gap-1">
            {delivery.success ? (
              <RiCheckboxCircleLine className="size-3.5 shrink-0" aria-hidden />
            ) : (
              <RiCloseCircleLine className="size-3.5 shrink-0" aria-hidden />
            )}
            {t(delivery.success ? "webhooks.deliveries.succeeded" : "webhooks.deliveries.failed")}
          </Chip>

          <Chip variant="caption" color={meta?.color ?? "soft"}>
            {meta ? t(meta.label) : delivery.event}
          </Chip>

          <code className="font-mono text-caption-1-regular text-text-tertiary" dir="ltr">
            {delivery.event}
          </code>
        </div>

        <span className="whitespace-nowrap text-caption-1-regular text-text-tertiary">
          {formatDateTime(delivery.created_at, locale)}
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-regular text-text-secondary">
        <span className="font-mono">
          {delivery.status_code !== null
            ? t("webhooks.deliveries.httpStatus", { code: delivery.status_code })
            : t("webhooks.deliveries.noStatus")}
        </span>
        {delivery.duration_ms !== null && (
          <span className="font-mono">{t("webhooks.deliveries.durationMs", { ms: delivery.duration_ms })}</span>
        )}
        <Chip variant="caption" color={delivery.attempt > 1 ? "orange" : "neutral"} className="py-0">
          {t("webhooks.deliveries.attempt", { n: delivery.attempt })}
        </Chip>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-caption-1-regular text-text-tertiary">
        <span>{t("webhooks.deliveries.deliveryId")}</span>
        <code className="min-w-0 font-mono break-all text-text-secondary select-all" dir="ltr">
          {delivery.delivery_id}
        </code>
      </div>

      {delivery.error && (
        <p className="rounded-xl bg-status-rose-background px-3 py-2 font-mono text-caption-1-regular break-words text-status-rose-text">
          {delivery.error}
        </p>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-2">
        <Button
          variant="ghost"
          size="xs"
          leadingIcon={RiCodeSSlashLine}
          trailingIcon={expanded ? RiArrowUpSLine : RiArrowDownSLine}
          aria-expanded={expanded}
          onClick={() => setExpanded((open) => !open)}
        >
          {t(expanded ? "webhooks.deliveries.hidePayload" : "webhooks.deliveries.showPayload")}
        </Button>
        {formattedPayload && <CopyButton text={formattedPayload} label={t("webhooks.deliveries.copyPayload")} />}
      </div>

      {formattedPayload && (
        <pre
          className="max-h-72 overflow-auto rounded-xl bg-background-primary-default p-3 font-mono text-caption-1-regular text-text-primary dark:bg-background-secondary-default"
          dir="ltr"
        >
          {formattedPayload}
        </pre>
      )}
    </li>
  );
}
