"use client";

import { RiAddLine, RiDeleteBinLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, fromLocalInput } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, useTargetMetrics, type Platform, type Snapshot, type Target } from "@/lib/queries";

import { formatCount, METRIC_FIELDS, SOURCE_LABEL, WINDOW_LABEL, type MetricField } from "../analytics/numbers";
import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";

type Fields = Record<MetricField, string>;
const EMPTY: Fields = { views: "", likes: "", comments: "", shares: "", saves: "" };

/**
 * Numbers for a published post, entered by hand in P1 (docs/06 §3): views, likes, comments, shares,
 * saves and when they were read. Blank means "the platform does not show it", never 0; the reading
 * time decides whether it counts as D+1, D+7, D+30 or another time.
 */
export function MetricsPanel({
  target,
  platform,
  startOpen = false,
}: {
  target: Target;
  platform: Platform | undefined;
  startOpen?: boolean;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const snapshots = useTargetMetrics(target.id);
  const [open, setOpen] = useState(startOpen);
  const [fields, setFields] = useState<Fields>(EMPTY);
  const [when, setWhen] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Snapshot | null>(null);

  async function refresh() {
    await client.invalidateQueries({ queryKey: keys.metrics(target.id) });
    void client.invalidateQueries({ queryKey: keys.analyticsAll });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const numbers = Object.fromEntries(
      METRIC_FIELDS.filter((name) => fields[name].trim() !== "").map((name) => [name, Number(fields[name])]),
    );
    if (Object.keys(numbers).length === 0) {
      setError(t("errors.NO_METRICS"));
      return;
    }
    if (Object.values(numbers).some((n) => !Number.isInteger(n) || n < 0)) {
      setError(t("errors.INVALID_METRICS"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const captured = fromLocalInput(when);
      await api<Snapshot>(`/posts/${encodeURIComponent(target.id)}/metrics`, {
        method: "POST",
        body: captured ? { ...numbers, captured_at: captured } : numbers,
      });
      await refresh();
      setFields(EMPTY);
      setWhen("");
      setOpen(false);
      notify(t("metrics.saved"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const rows = snapshots.data ?? [];
  // The platform's own word ("转帖" on X, "赞同" on 知乎), so the person knows which number to copy.
  const label = (name: MetricField) => {
    const own = platform?.metric_labels[name];
    return own ? (locale === "en" ? own.en : own.zh) : t(`metrics.field.${name}`);
  };
  return (
    <section className="flex flex-col gap-3" aria-label={t("metrics.title")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-body-medium text-text-primary">{t("metrics.title")}</span>
        {!open && (
          <Button variant="secondary" size="small" leadingIcon={RiAddLine} onClick={() => setOpen(true)}>
            {t("metrics.add")}
          </Button>
        )}
      </div>

      {open && (
        <form onSubmit={submit} className="flex flex-col gap-3 rounded-xl border border-border-button-default p-3">
          <p className="text-caption-1-regular text-text-tertiary">{t("metrics.formHint")}</p>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {METRIC_FIELDS.map((name) => (
              <Input
                key={name}
                label={label(name)}
                type="number"
                inputMode="numeric"
                size="small"
                value={fields[name]}
                onChange={(value) => setFields((previous) => ({ ...previous, [name]: value }))}
              />
            ))}
          </div>
          <Input
            label={t("metrics.readAt")}
            type="datetime-local"
            size="small"
            value={when}
            onChange={setWhen}
            hint={t("metrics.readAtHint")}
          />
          <FormError message={error} />
          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              size="small"
              type="button"
              onClick={() => {
                setOpen(false);
                setError(null);
              }}
            >
              {t("common.cancel")}
            </Button>
            <Button size="small" type="submit" disabled={busy}>
              {busy ? t("common.saving") : t("metrics.save")}
            </Button>
          </div>
        </form>
      )}

      {snapshots.isError ? (
        <FormError message={errorMessage(snapshots.error, t)} />
      ) : rows.length === 0 ? (
        !snapshots.isPending && <p className="text-body-2-regular text-text-tertiary">{t("metrics.none")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-start text-body-2-regular">
            <thead>
              <tr className="text-caption-1-medium text-text-tertiary">
                <th className="py-1 pe-3 text-start font-medium">{t("metrics.readAt")}</th>
                {METRIC_FIELDS.map((name) => (
                  <th key={name} className="px-2 py-1 text-end font-medium">
                    {label(name)}
                  </th>
                ))}
                <th className="py-1 ps-2" aria-label={t("common.delete")} />
              </tr>
            </thead>
            <tbody>
              {[...rows].reverse().map((row) => (
                <tr key={row.id} className="border-t border-separator-border text-text-primary">
                  <td className="py-1.5 pe-3">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <Chip variant="caption" color={row.window_kind === "custom" ? "soft" : "blue"}>
                        {t(WINDOW_LABEL[row.window_kind])}
                      </Chip>
                      <span className="whitespace-nowrap text-text-secondary">{formatDateTime(row.captured_at, locale)}</span>
                      <span className="text-caption-1-regular text-text-tertiary">{t(SOURCE_LABEL[row.source])}</span>
                    </span>
                  </td>
                  {METRIC_FIELDS.map((name) => (
                    <td key={name} className="px-2 py-1.5 text-end tabular-nums">
                      {formatCount(row[name], locale)}
                    </td>
                  ))}
                  <td className="py-1.5 ps-2 text-end">
                    {row.source === "manual" && (
                      <IconButton
                        size="small"
                        icon={RiDeleteBinLine}
                        aria-label={t("metrics.delete")}
                        onClick={() => setDeleting(row)}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDelete
        isOpen={deleting !== null}
        onClose={() => setDeleting(null)}
        title={t("metrics.deleteTitle")}
        description={t("metrics.deleteBody", {
          time: deleting ? formatDateTime(deleting.captured_at, locale) : "",
        })}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          if (!deleting) return;
          await api(`/posts/${encodeURIComponent(target.id)}/metrics/${deleting.id}`, { method: "DELETE" });
          await refresh();
          notify(t("metrics.deleted"));
        }}
      />
    </section>
  );
}
