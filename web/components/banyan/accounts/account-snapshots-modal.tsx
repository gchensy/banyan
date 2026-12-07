"use client";

import { RiAddLine, RiDeleteBinLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { api, errorMessage } from "@/lib/api";
import { formatDay, localDayKey } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  METRIC_SOURCES,
  useAccountSnapshots,
  type Account,
  type AccountSnapshot,
  type MetricSource,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import {
  ACCOUNT_METRIC_FIELDS,
  formatCount,
  SOURCE_LABEL,
  type AccountMetricField,
} from "../analytics/numbers";
import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { ErrorState, Skeleton } from "../ui/states";

const ALL_SOURCES = "all";
const HISTORY_PAGE_SIZE = 20;

type MetricInputs = Record<AccountMetricField, string>;

const EMPTY_INPUTS: MetricInputs = {
  followers: "",
  following: "",
  posts_count: "",
  likes_total: "",
  reads_total: "",
  collects_total: "",
};

const SOURCE_CHIP_COLOR: Record<MetricSource, "lime" | "blue" | "purple" | "soft"> = {
  api: "lime",
  mcp: "blue",
  import: "purple",
  manual: "soft",
};

const INTEGER_RE = /^\d+$/;

/**
 * Manual snapshot backfill form (`POST /api/v1/accounts/{id}/snapshots`, docs/04 §5).
 * Blank fields explicitly send `null` (never `0`); dates in the future and negative counts are rejected.
 */
export function ManualSnapshotForm({
  accountId,
  onSaved,
  onCancel,
}: {
  accountId: string;
  onSaved?: () => void;
  onCancel?: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const today = useMemo(() => localDayKey(new Date()), []);
  const [capturedOn, setCapturedOn] = useState(today);
  const [fields, setFields] = useState<MetricInputs>(EMPTY_INPUTS);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);

    const currentToday = localDayKey(new Date());
    if (capturedOn && capturedOn > currentToday) {
      setError(t("errors.CAPTURED_IN_FUTURE"));
      return;
    }

    const payload: Record<AccountMetricField, number | null> = {
      followers: null,
      following: null,
      posts_count: null,
      likes_total: null,
      reads_total: null,
      collects_total: null,
    };
    let hasAny = false;

    for (const name of ACCOUNT_METRIC_FIELDS) {
      const raw = fields[name].trim();
      if (raw === "") {
        payload[name] = null;
        continue;
      }
      if (!INTEGER_RE.test(raw)) {
        setError(t("errors.INVALID_METRICS"));
        return;
      }
      const parsed = Number(raw);
      if (!Number.isSafeInteger(parsed) || parsed < 0) {
        setError(t("errors.INVALID_METRICS"));
        return;
      }
      payload[name] = parsed;
      hasAny = true;
    }

    if (!hasAny) {
      setError(t("errors.NO_METRICS"));
      return;
    }

    setBusy(true);
    try {
      await api<AccountSnapshot>(`/accounts/${encodeURIComponent(accountId)}/snapshots`, {
        method: "POST",
        body: {
          captured_on: capturedOn || null,
          ...payload,
        },
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.accountSnapshotsAll }),
        client.invalidateQueries({ queryKey: keys.analyticsAll }),
        client.invalidateQueries({ queryKey: keys.overview }),
      ]);
      setFields(EMPTY_INPUTS);
      notify(t("accounts.snapshots.saved"));
      onSaved?.();
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3 rounded-2xl border border-border-button-default bg-background-primary-default p-4 dark:bg-background-tertiary-default" noValidate>
      <div className="flex flex-col gap-0.5">
        <h3 className="text-body-semibold text-text-primary">{t("accounts.snapshots.addTitle")}</h3>
        <p className="text-caption-1-regular text-text-tertiary">{t("accounts.snapshots.metricsHint")}</p>
      </div>

      <Input
        size="small"
        type="date"
        label={t("accounts.snapshots.capturedOn")}
        hint={t("accounts.snapshots.capturedOnHint")}
        value={capturedOn}
        onChange={setCapturedOn}
      />

      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
        {ACCOUNT_METRIC_FIELDS.map((name) => (
          <Input
            key={name}
            size="small"
            type="number"
            inputMode="numeric"
            label={t(`fields.${name}`)}
            value={fields[name]}
            onChange={(value) => setFields((prev) => ({ ...prev, [name]: value }))}
          />
        ))}
      </div>

      <FormError message={error} />

      <div className="flex justify-end gap-2">
        {onCancel && (
          <Button type="button" variant="secondary" size="small" onClick={onCancel}>
            {t("common.cancel")}
          </Button>
        )}
        <Button type="submit" size="small" leadingIcon={RiAddLine} disabled={busy}>
          {busy ? t("common.saving") : t("accounts.snapshots.save")}
        </Button>
      </div>
    </form>
  );
}

/**
 * Snapshot history table for one account (`GET /api/v1/accounts/{id}/snapshots`), with source filter,
 * pagination, `"—"` for missing values (never `0`), and delete action strictly restricted to
 * `source === "manual"` (`DELETE /api/v1/accounts/{id}/snapshots/{snapshot_id}`).
 */
export function AccountSnapshotHistory({
  accountId,
  onRequestDelete,
}: {
  accountId: string;
  onRequestDelete: (snapshot: AccountSnapshot) => void;
}) {
  const { t, locale } = useI18n();
  const [source, setSource] = useState<MetricSource | null>(null);
  const [offset, setOffset] = useState(0);

  const query = useAccountSnapshots(accountId, {
    source,
    limit: HISTORY_PAGE_SIZE,
    offset,
  });

  const sourceOptions = useMemo(
    () => [
      { id: ALL_SOURCES, label: t("accounts.snapshots.allSources") },
      ...METRIC_SOURCES.map((src) => ({ id: src, label: t(SOURCE_LABEL[src]) })),
    ],
    [t],
  );

  const page = Math.floor(offset / HISTORY_PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil((query.data?.total ?? 0) / HISTORY_PAGE_SIZE));

  return (
    <section className="flex flex-col gap-3" aria-label={t("accounts.snapshots.historyTitle")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="text-body-semibold text-text-primary">{t("accounts.snapshots.historyTitle")}</h3>
          {query.data && (
            <span className="text-caption-1-regular text-text-tertiary">
              {t("accounts.snapshots.historyCount", { count: query.data.total })}
            </span>
          )}
        </div>
        <SelectField
          aria-label={t("accounts.snapshots.columns.source")}
          size="sm"
          className="w-40"
          value={source ?? ALL_SOURCES}
          onChange={(next) => {
            setSource(next === ALL_SOURCES ? null : (next as MetricSource));
            setOffset(0);
          }}
          options={sourceOptions}
        />
      </div>

      {query.isPending ? (
        <Skeleton className="h-32" />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.items.length === 0 ? (
        <p className="rounded-xl bg-background-secondary-default px-3.5 py-4 text-body-2-regular text-text-tertiary dark:bg-background-tertiary-default">
          {t("accounts.snapshots.empty")}
        </p>
      ) : (
        <>
          <div className={cx("overflow-x-auto", query.isPlaceholderData && "opacity-60")}>
            <table className="w-full min-w-[680px] text-body-2-regular">
              <thead>
                <tr className="text-caption-1-medium text-text-tertiary">
                  <th className="py-1.5 pe-3 text-start font-medium">{t("accounts.snapshots.columns.date")}</th>
                  <th className="px-2 py-1.5 text-start font-medium">{t("accounts.snapshots.columns.source")}</th>
                  {ACCOUNT_METRIC_FIELDS.map((name) => (
                    <th key={name} className="px-2 py-1.5 text-end font-medium">
                      {t(`fields.${name}`)}
                    </th>
                  ))}
                  <th className="py-1.5 ps-2 text-end font-medium" aria-label={t("common.delete")} />
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((row) => (
                  <tr key={row.id} className="border-t border-separator-border text-text-primary">
                    <td className="py-2 pe-3 whitespace-nowrap font-medium">
                      {formatDay(row.captured_on, locale)}
                    </td>
                    <td className="px-2 py-2 whitespace-nowrap">
                      <Chip variant="caption" color={SOURCE_CHIP_COLOR[row.source]}>
                        {t(SOURCE_LABEL[row.source])}
                      </Chip>
                    </td>
                    {ACCOUNT_METRIC_FIELDS.map((name) => (
                      <td key={name} className="px-2 py-2 text-end tabular-nums">
                        {formatCount(row[name], locale)}
                      </td>
                    ))}
                    <td className="py-2 ps-2 text-end">
                      {row.source === "manual" && (
                        <IconButton
                          size="small"
                          icon={RiDeleteBinLine}
                          aria-label={t("accounts.snapshots.deleteAria", { date: formatDay(row.captured_on, locale) })}
                          onClick={() => onRequestDelete(row)}
                        />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totalPages > 1 && (
            <Pagination
              page={page}
              totalPages={totalPages}
              onChange={(nextPage) => setOffset((nextPage - 1) * HISTORY_PAGE_SIZE)}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="self-end"
            />
          )}
        </>
      )}

      <p className="text-caption-1-regular text-text-tertiary">{t("accounts.snapshots.manualOnlyNote")}</p>
    </section>
  );
}

/**
 * Combined modal for Manual Snapshot Backfill + Snapshot History (used from `/accounts` and `/analytics`).
 * Nests `ConfirmDelete` cleanly inside the parent `Modal` with `dismissable={!deleting}`.
 */
export function AccountSnapshotsModal({
  account,
  onClose,
}: {
  account: Pick<Account, "id" | "display_name">;
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [deleting, setDeleting] = useState<AccountSnapshot | null>(null);

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("accounts.snapshots.modalTitle", { name: account.display_name })}
      description={t("accounts.snapshots.modalDescription")}
      size="xl"
      dismissable={deleting === null}
    >
      <ManualSnapshotForm accountId={account.id} />

      <AccountSnapshotHistory accountId={account.id} onRequestDelete={setDeleting} />

      <ConfirmDelete
        isOpen={deleting !== null}
        onClose={() => setDeleting(null)}
        title={t("accounts.snapshots.deleteTitle")}
        description={t("accounts.snapshots.deleteBody", {
          date: deleting ? formatDay(deleting.captured_on, locale) : "",
        })}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          if (!deleting) return;
          await api(`/accounts/${encodeURIComponent(account.id)}/snapshots/${encodeURIComponent(deleting.id)}`, {
            method: "DELETE",
          });
          await Promise.all([
            client.invalidateQueries({ queryKey: keys.accountSnapshotsAll }),
            client.invalidateQueries({ queryKey: keys.analyticsAll }),
            client.invalidateQueries({ queryKey: keys.overview }),
          ]);
          notify(t("accounts.snapshots.deleted"));
        }}
      />
    </Modal>
  );
}
