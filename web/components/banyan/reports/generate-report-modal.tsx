"use client";

import { RiFileChartLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, type ReportDetail } from "@/lib/queries";

import { navigate } from "../link";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { isMondayDate, snapToMonday } from "./report-data";

/**
 * Modal for generating (or regenerating via upsert) a Mon–Sun weekly report
 * (`POST /api/v1/reports/generate`, docs/06 §6).
 */
export function GenerateReportModal({
  isOpen,
  onClose,
}: {
  isOpen: boolean;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [periodStart, setPeriodStart] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const trimmed = periodStart.trim();
  const notMonday = Boolean(trimmed) && !isMondayDate(trimmed);
  const suggestedMonday = notMonday ? snapToMonday(trimmed) : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (notMonday) {
      setError(t("errors.INVALID_PERIOD_START"));
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      const created = await api<ReportDetail>("/reports/generate", {
        method: "POST",
        body: { period_start: trimmed || null },
      });
      await client.invalidateQueries({ queryKey: keys.reportsAll });
      client.setQueryData(keys.report(created.id), created);
      notify(
        t("reports.generatedNotice", {
          start: created.period_start,
          end: created.period_end,
        }),
        "success",
      );
      onClose();
      navigate(`/reports/${encodeURIComponent(created.id)}`);
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={t("reports.generate.title")}
      description={t("reports.generate.description")}
    >
      <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <Input
            type="date"
            label={t("reports.generate.periodStartLabel")}
            hint={notMonday ? t("errors.INVALID_PERIOD_START") : t("reports.generate.periodStartHint")}
            isInvalid={notMonday}
            value={periodStart}
            onChange={(next) => {
              setPeriodStart(next);
              setError(null);
            }}
          />
          {suggestedMonday && (
            <div className="flex items-center justify-between gap-2 rounded-xl bg-status-yellow-background px-3 py-2 text-caption-1-regular text-status-yellow-text">
              <span>{t("reports.generate.notMondayHint", { monday: suggestedMonday })}</span>
              <Button
                type="button"
                size="xs"
                variant="secondary"
                onClick={() => {
                  setPeriodStart(suggestedMonday);
                  setError(null);
                }}
              >
                {t("reports.generate.useMonday")}
              </Button>
            </div>
          )}
        </div>

        <p className="text-caption-1-regular text-text-tertiary">{t("reports.generate.upsertNote")}</p>

        <FormError message={error} />

        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="secondary" size="small" onClick={onClose} disabled={submitting}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            size="small"
            leadingIcon={RiFileChartLine}
            disabled={submitting || notMonday}
          >
            {submitting ? t("reports.generate.submitting") : t("reports.generate.submit")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
