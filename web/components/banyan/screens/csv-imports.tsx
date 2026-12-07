"use client";

import {
  RiAlertFill,
  RiArrowGoBackLine,
  RiArrowLeftLine,
  RiCheckLine,
  RiCheckboxCircleLine,
  RiEyeLine,
  RiFileTextLine,
  RiInformationLine,
  RiLineChartLine,
  RiUploadCloud2Line,
  RiUserSmileLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState, type DragEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Pagination } from "@/components/base/pagination/pagination";
import { RadioCard } from "@/components/base/radio/radio-card";
import { RadioGroup } from "@/components/base/radio/radio";
import { api, ApiError, apiUpload, errorMessage } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { Locale, MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  IMPORT_KINDS,
  IMPORT_STATUSES,
  keys,
  platformName,
  useAccounts,
  useImport,
  useImports,
  usePlatforms,
  type Account,
  type CsvUploadOut,
  type ImportCommitOut,
  type ImportKind,
  type ImportPreviewOut,
  type ImportPreviewRow,
  type ImportRollbackOut,
  type ImportRowStatus,
  type ImportStatus,
  type MetricImport,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { formatCount, WINDOW_LABEL } from "../analytics/numbers";
import { AppLink, appLink } from "../link";
import { PageHeader, Panel } from "../page";
import { ConfirmDelete } from "../ui/confirm";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";
import { AnalyticsSubNav } from "./account-analytics";

const MAX_CSV_BYTES = 10 * 1024 * 1024; // 10 MiB strict client guard matching backend MAX_CSV_BYTES
const HISTORY_PAGE_SIZE = 20;
const NONE = "__none__";
const IGNORE = "__ignore__";

const ACCOUNT_TARGET_FIELDS = [
  "captured_on",
  "account_handle",
  "platform_code",
  "followers",
  "following",
  "posts_count",
  "likes_total",
  "reads_total",
  "collects_total",
] as const;

const POST_TARGET_FIELDS = [
  "post_url",
  "external_id",
  "target_id",
  "captured_at",
  "views",
  "likes",
  "comments",
  "shares",
  "saves",
] as const;

const STATUS_CHIP: Record<ImportStatus, "soft" | "blue" | "lime" | "rose" | "neutral"> = {
  pending: "soft",
  previewed: "blue",
  committed: "lime",
  failed: "rose",
  rolled_back: "neutral",
};

const ROW_STATUS_CHIP: Record<ImportRowStatus, "lime" | "yellow" | "rose"> = {
  create: "lime",
  overwrite: "yellow",
  error: "rose",
};

function targetFieldsFor(kind: ImportKind): readonly string[] {
  return kind === "account_snapshots" ? ACCOUNT_TARGET_FIELDS : POST_TARGET_FIELDS;
}

function fieldLabel(field: string, t: ReturnType<typeof useI18n>["t"]): string {
  const metricKey = `metrics.field.${field}` as MessageKey;
  if (field === "views" || field === "likes" || field === "comments" || field === "shares" || field === "saves") {
    return t(metricKey);
  }
  const key = `fields.${field}` as MessageKey;
  const translated = t(key);
  return translated === key ? field : translated;
}

function delimiterLabel(delim: string, t: ReturnType<typeof useI18n>["t"]): string {
  if (delim === "\t") return t("imports.delimiter.tab");
  if (delim === ";") return t("imports.delimiter.semicolon");
  return t("imports.delimiter.comma");
}

function formatPreviewValue(
  key: string,
  value: unknown,
  locale: Locale,
  t: ReturnType<typeof useI18n>["t"],
): string {
  if (value == null || value === "") return "—";
  if (key === "window_kind" && typeof value === "string" && value in WINDOW_LABEL) {
    return t(WINDOW_LABEL[value as keyof typeof WINDOW_LABEL]);
  }
  if (typeof value === "number") return formatCount(value, locale);
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** `/analytics/imports` (and `/imports`): 3-step CSV metric import wizard & batch rollback history (docs/04 §5). */
export function CsvImportsScreen() {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const accounts = useAccounts();
  const platforms = usePlatforms();

  // --- Wizard state ------------------------------------------------------------------------------
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [kind, setKind] = useState<ImportKind>("account_snapshots");
  const [platformCode, setPlatformCode] = useState<string | null>(null);
  const [accountId, setAccountId] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadPercent, setUploadPercent] = useState(0);
  const [wizardError, setWizardError] = useState<string | null>(null);

  const [uploadResult, setUploadResult] = useState<CsvUploadOut | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [previewResult, setPreviewResult] = useState<ImportPreviewOut | null>(null);
  const [previewDirty, setPreviewDirty] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [skipErrors, setSkipErrors] = useState(true);
  const [committing, setCommitting] = useState(false);
  const [commitResult, setCommitResult] = useState<ImportCommitOut | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);

  // --- History & Rollback state ------------------------------------------------------------------
  const [historyKind, setHistoryKind] = useState<ImportKind | null>(null);
  const [historyStatus, setHistoryStatus] = useState<ImportStatus | null>(null);
  const [historyAccountId, setHistoryAccountId] = useState<string | null>(null);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [rollbackTarget, setRollbackTarget] = useState<MetricImport | null>(null);

  const history = useImports({
    kind: historyKind,
    status: historyStatus,
    account_id: historyAccountId,
    limit: HISTORY_PAGE_SIZE,
    offset: historyOffset,
  });

  const accountList = accounts.data ?? [];
  const platformList = platforms.data ?? [];

  const filteredAccountsForWizard = useMemo(
    () => (platformCode ? accountList.filter((a) => a.platform_code === platformCode) : accountList),
    [accountList, platformCode],
  );

  const platformOptions = useMemo(
    () => [
      { id: NONE, label: t("imports.step1.platformAny") },
      ...platformList.map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
    ],
    [platformList, locale, t],
  );

  const wizardAccountOptions = useMemo(
    () => [
      { id: NONE, label: t("imports.step1.accountAny") },
      ...filteredAccountsForWizard.map((a) => ({
        id: a.id,
        label: `${a.display_name} (${platformName(platformList.find((p) => p.code === a.platform_code), a.platform_code, locale)})`,
      })),
    ],
    [filteredAccountsForWizard, platformList, locale, t],
  );

  const allowedFields = useMemo(() => targetFieldsFor(kind), [kind]);
  const mappingFieldOptions = useMemo(
    () => [
      { id: IGNORE, label: t("imports.step2.ignoreColumn") },
      ...allowedFields.map((field) => ({ id: field, label: fieldLabel(field, t) })),
    ],
    [allowedFields, t],
  );

  async function invalidateAfterWrite(batchId?: string) {
    await Promise.all([
      client.invalidateQueries({ queryKey: keys.importsAll }),
      ...(batchId ? [client.invalidateQueries({ queryKey: keys.importOne(batchId) })] : []),
      client.invalidateQueries({ queryKey: keys.accountSnapshotsAll }),
      client.invalidateQueries({ queryKey: keys.analyticsAll }),
      client.invalidateQueries({ queryKey: keys.accounts }),
      client.invalidateQueries({ queryKey: keys.overview }),
      client.invalidateQueries({ queryKey: keys.metricsAll }),
    ]);
  }

  function resetWizard() {
    setStep(1);
    setFile(null);
    setUploadResult(null);
    setMapping({});
    setPreviewResult(null);
    setPreviewDirty(false);
    setSkipErrors(true);
    setCommitResult(null);
    setWizardError(null);
    setUploadPercent(0);
  }

  function pickFile(candidate: File | null | undefined) {
    if (!candidate) return;
    setWizardError(null);
    if (!candidate.name.toLowerCase().endsWith(".csv")) {
      setWizardError(t("imports.step1.notCsv"));
      return;
    }
    if (candidate.size === 0) {
      setWizardError(t("errors.EMPTY_CSV"));
      return;
    }
    if (candidate.size > MAX_CSV_BYTES) {
      setWizardError(t("imports.step1.fileTooLarge"));
      return;
    }
    setFile(candidate);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragOver(false);
    pickFile(event.dataTransfer.files?.[0]);
  }

  async function handleUpload() {
    if (!file) {
      setWizardError(t("imports.step1.noFile"));
      return;
    }
    if (file.size > MAX_CSV_BYTES) {
      setWizardError(t("imports.step1.fileTooLarge"));
      return;
    }
    setUploading(true);
    setUploadPercent(0);
    setWizardError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("kind", kind);
      if (accountId) form.append("account_id", accountId);
      if (platformCode) form.append("platform_code", platformCode);

      const { data } = await apiUpload<CsvUploadOut>("/imports/csv", form, {
        onProgress: (fraction) => setUploadPercent(Math.round(fraction * 100)),
      });
      setUploadResult(data);
      setKind(data.guessed_kind);
      setMapping({ ...data.guessed_mapping });
      setPreviewResult(null);
      setPreviewDirty(false);
      setCommitResult(null);
      setStep(2);
      await client.invalidateQueries({ queryKey: keys.importsAll });
    } catch (err) {
      if (err instanceof ApiError && err.code === "FILE_TOO_LARGE") {
        setWizardError(t("imports.step1.fileTooLarge"));
      } else {
        setWizardError(errorMessage(err, t));
      }
    } finally {
      setUploading(false);
    }
  }

  function updateColumnMapping(csvHeader: string, nextField: string) {
    setMapping((prev) => {
      const updated: Record<string, string> = { ...prev };
      if (nextField === IGNORE) {
        delete updated[csvHeader];
      } else {
        // Reassign cleanly if another CSV column was mapped to the same Banyan target field.
        for (const [col, target] of Object.entries(updated)) {
          if (col !== csvHeader && target === nextField) delete updated[col];
        }
        updated[csvHeader] = nextField;
      }
      return updated;
    });
    if (previewResult) setPreviewDirty(true);
    setWizardError(null);
  }

  function handleKindChangeInStep2(nextKind: ImportKind) {
    setKind(nextKind);
    const allowed = new Set(targetFieldsFor(nextKind));
    setMapping((prev) => {
      const filtered: Record<string, string> = {};
      for (const [col, target] of Object.entries(prev)) {
        if (allowed.has(target)) filtered[col] = target;
      }
      return filtered;
    });
    if (previewResult) setPreviewDirty(true);
    setWizardError(null);
  }

  async function handlePreview() {
    if (!uploadResult) return;
    setPreviewing(true);
    setWizardError(null);
    try {
      const data = await api<ImportPreviewOut>(
        `/imports/${encodeURIComponent(uploadResult.import_id)}/preview`,
        {
          method: "POST",
          body: {
            kind,
            mapping,
            account_id: accountId ?? null,
            platform_code: platformCode ?? null,
          },
        },
      );
      setPreviewResult(data);
      setPreviewDirty(false);
      await client.invalidateQueries({ queryKey: keys.importsAll });
    } catch (err) {
      setWizardError(errorMessage(err, t));
    } finally {
      setPreviewing(false);
    }
  }

  async function handleCommit() {
    if (!uploadResult || !previewResult || previewDirty) return;
    setCommitting(true);
    setWizardError(null);
    try {
      const data = await api<ImportCommitOut>(
        `/imports/${encodeURIComponent(uploadResult.import_id)}/commit`,
        {
          method: "POST",
          body: { skip_errors: skipErrors },
        },
      );
      setCommitResult(data);
      setStep(3);
      await invalidateAfterWrite(data.id);
      notify(t("imports.step3.title"));
    } catch (err) {
      setWizardError(errorMessage(err, t));
    } finally {
      setCommitting(false);
    }
  }

  async function executeRollback(batch: MetricImport) {
    const result = await api<ImportRollbackOut>(
      `/imports/${encodeURIComponent(batch.id)}/rollback`,
      { method: "POST" },
    );
    if (commitResult && commitResult.id === result.id) {
      setCommitResult((prev) =>
        prev ? { ...prev, status: result.status, rolled_back_at: result.rolled_back_at } : null,
      );
    }
    await invalidateAfterWrite(result.id);
    notify(t("imports.history.rolledBackNotice", { count: result.rows_deleted }));
  }

  const headerActions = (
    <>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiArrowLeftLine} {...appLink("/analytics")}>
        {t("imports.backToAnalytics")}
      </ButtonLink>
      <ButtonLink size="small" variant="secondary" leadingIcon={RiUserSmileLine} {...appLink("/accounts")}>
        {t("imports.backToAccounts")}
      </ButtonLink>
    </>
  );

  const canCommit =
    Boolean(previewResult) &&
    !previewDirty &&
    (previewResult?.valid_count ?? 0) > 0 &&
    ((previewResult?.error_count ?? 0) === 0 || skipErrors);

  return (
    <>
      <PageHeader title={t("imports.title")} subtitle={t("imports.subtitle")} actions={headerActions} />

      <AnalyticsSubNav active="imports" />

      {/* --- 3-Step Import Wizard --------------------------------------------------------------- */}
      <Panel
        title={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t("imports.wizardTitle")}</span>
            <ol className="flex flex-wrap items-center gap-1.5 text-caption-1-medium">
              {([1, 2, 3] as const).map((n) => {
                const active = step === n;
                const completed = step > n;
                const labelKey: MessageKey =
                  n === 1 ? "imports.steps.step1" : n === 2 ? "imports.steps.step2" : "imports.steps.step3";
                return (
                  <li key={n}>
                    <Chip variant="caption" color={active ? "blue" : completed ? "lime" : "soft"}>
                      {completed && <RiCheckLine className="me-0.5 size-3.5" aria-hidden />}
                      {t(labelKey)}
                    </Chip>
                  </li>
                );
              })}
            </ol>
          </div>
        }
      >
        {step === 1 && (
          <div className="flex flex-col gap-4">
            <RadioGroup
              aria-label={t("imports.step1.kindLabel")}
              value={kind}
              onChange={(value) => setKind(value as ImportKind)}
              className="grid gap-3 sm:grid-cols-2"
            >
              {IMPORT_KINDS.map((k) => (
                <RadioCard
                  key={k}
                  value={k}
                  title={t(`imports.kind.${k}`)}
                  description={t(`imports.kindDescription.${k}`)}
                />
              ))}
            </RadioGroup>

            <div className="grid gap-3 sm:grid-cols-2">
              <SelectField
                label={t("imports.step1.platformLabel")}
                size="sm"
                value={platformCode ?? NONE}
                onChange={(next) => {
                  const nextPlatform = next === NONE ? null : next;
                  setPlatformCode(nextPlatform);
                  if (nextPlatform && accountId) {
                    const currentAcct = accountList.find((a) => a.id === accountId);
                    if (currentAcct && currentAcct.platform_code !== nextPlatform) setAccountId(null);
                  }
                }}
                options={platformOptions}
              />
              <SelectField
                label={t("imports.step1.accountLabel")}
                hint={t("imports.step1.accountHint")}
                size="sm"
                value={accountId ?? NONE}
                onChange={(next) => {
                  const nextAcctId = next === NONE ? null : next;
                  setAccountId(nextAcctId);
                  if (nextAcctId) {
                    const acct = accountList.find((a) => a.id === nextAcctId);
                    if (acct && platformCode && acct.platform_code !== platformCode) {
                      setPlatformCode(acct.platform_code);
                    }
                  }
                }}
                options={wizardAccountOptions}
              />
            </div>

            {/* Drag-and-drop CSV selector with <= 10 MiB client guard */}
            <div
              role="button"
              tabIndex={0}
              aria-label={t("imports.step1.dropzoneLabel")}
              onClick={() => fileInputRef.current?.click()}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
              onDragOver={(event) => {
                event.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
              className={cx(
                "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed px-4 py-8 text-center transition-colors outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                dragOver
                  ? "border-accent-500 bg-background-primary-hover"
                  : "border-border-checkbox-default bg-background-primary-default hover:border-border-button-active dark:bg-background-tertiary-default",
              )}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,text/csv"
                className="sr-only"
                tabIndex={-1}
                aria-label={t("imports.step1.dropzoneLabel")}
                onChange={(event) => {
                  pickFile(event.target.files?.[0]);
                  event.target.value = "";
                }}
              />
              <span className="flex size-10 items-center justify-center rounded-full bg-background-secondary-default text-foreground-icon-secondary">
                {file ? <RiFileTextLine className="size-5" aria-hidden /> : <RiUploadCloud2Line className="size-5" aria-hidden />}
              </span>
              {file ? (
                <div className="flex flex-col items-center gap-1">
                  <p className="text-body-medium text-text-primary">
                    {t("imports.step1.selectedFile", { name: file.name, size: formatBytes(file.size) })}
                  </p>
                  <span className="text-caption-1-medium text-accent-500">{t("imports.step1.changeFile")}</span>
                </div>
              ) : (
                <div className="flex flex-col items-center gap-1">
                  <p className="text-body-medium text-text-primary">{t("imports.step1.dropzonePrompt")}</p>
                  <p className="text-caption-1-regular text-text-tertiary">{t("imports.step1.dropzoneHint")}</p>
                </div>
              )}
            </div>

            <FormError message={wizardError} />

            <div className="flex justify-end">
              <Button leadingIcon={RiUploadCloud2Line} disabled={!file || uploading} onClick={() => void handleUpload()}>
                {uploading ? t("imports.step1.uploading", { percent: uploadPercent }) : t("imports.step1.upload")}
              </Button>
            </div>
          </div>
        )}

        {step === 2 && uploadResult && (
          <div className="flex flex-col gap-4">
            {/* Detected metadata strip */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-background-primary-default p-3.5 dark:bg-background-tertiary-default">
              <dl className="flex flex-wrap items-center gap-x-5 gap-y-2 text-body-2-regular">
                <div className="flex flex-col">
                  <dt className="text-caption-1-regular text-text-tertiary">{t("imports.step2.fileName")}</dt>
                  <dd className="font-medium text-text-primary">{uploadResult.file_name}</dd>
                </div>
                <div className="flex flex-col">
                  <dt className="text-caption-1-regular text-text-tertiary">{t("imports.step2.encoding")}</dt>
                  <dd className="font-mono text-text-primary">{uploadResult.encoding}</dd>
                </div>
                <div className="flex flex-col">
                  <dt className="text-caption-1-regular text-text-tertiary">{t("imports.step2.delimiter")}</dt>
                  <dd className="text-text-primary">{delimiterLabel(uploadResult.delimiter, t)}</dd>
                </div>
                <div className="flex flex-col">
                  <dt className="text-caption-1-regular text-text-tertiary">{t("imports.step2.rowsTotal")}</dt>
                  <dd className="tabular-nums text-text-primary">{uploadResult.rows_total.toLocaleString(locale)}</dd>
                </div>
                <div className="flex flex-col">
                  <dt className="text-caption-1-regular text-text-tertiary">{t("imports.step2.headersCount")}</dt>
                  <dd className="tabular-nums text-text-primary">{uploadResult.headers.length}</dd>
                </div>
              </dl>
              <Button size="small" variant="secondary" onClick={resetWizard}>
                {t("imports.step2.reupload")}
              </Button>
            </div>

            {/* Kind & Default platform/account overrides */}
            <div className="grid gap-3 sm:grid-cols-3">
              <SelectField
                label={t("imports.step1.kindLabel")}
                size="sm"
                value={kind}
                onChange={(next) => handleKindChangeInStep2(next as ImportKind)}
                options={IMPORT_KINDS.map((k) => ({ id: k, label: t(`imports.kind.${k}`) }))}
              />
              <SelectField
                label={t("imports.step1.platformLabel")}
                size="sm"
                value={platformCode ?? NONE}
                onChange={(next) => {
                  const nextPlatform = next === NONE ? null : next;
                  setPlatformCode(nextPlatform);
                  if (nextPlatform && accountId) {
                    const acct = accountList.find((a) => a.id === accountId);
                    if (acct && acct.platform_code !== nextPlatform) setAccountId(null);
                  }
                  if (previewResult) setPreviewDirty(true);
                }}
                options={platformOptions}
              />
              <SelectField
                label={t("imports.step1.accountLabel")}
                size="sm"
                value={accountId ?? NONE}
                onChange={(next) => {
                  const nextAcctId = next === NONE ? null : next;
                  setAccountId(nextAcctId);
                  if (nextAcctId) {
                    const acct = accountList.find((a) => a.id === nextAcctId);
                    if (acct && platformCode && acct.platform_code !== platformCode) {
                      setPlatformCode(acct.platform_code);
                    }
                  }
                  if (previewResult) setPreviewDirty(true);
                }}
                options={wizardAccountOptions}
              />
            </div>

            {/* Interactive column mapping table */}
            <div className="flex flex-col gap-2">
              <h3 className="text-body-semibold text-text-primary">{t("imports.step2.mappingTitle")}</h3>
              <p className="text-caption-1-regular text-text-tertiary">{t("imports.step2.mappingHint")}</p>
              <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 dark:bg-background-tertiary-default">
                <table className="w-full min-w-[560px] text-body-2-regular">
                  <thead>
                    <tr className="text-caption-1-medium text-text-tertiary">
                      <th className="py-1.5 pe-3 text-start font-medium">{t("imports.step2.csvColumn")}</th>
                      <th className="px-2 py-1.5 text-start font-medium">{t("imports.step2.samples")}</th>
                      <th className="py-1.5 ps-2 text-start font-medium">{t("imports.step2.targetField")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {uploadResult.headers.map((header) => {
                      const samples = uploadResult.sample_rows
                        .map((row) => row[header])
                        .filter((v) => v && v.trim() !== "")
                        .slice(0, 3);
                      const mapped = mapping[header] ?? IGNORE;
                      return (
                        <tr key={header} className="border-t border-separator-border align-middle">
                          <td className="py-2 pe-3 font-mono text-caption-1-medium text-text-primary">{header}</td>
                          <td className="max-w-[260px] truncate px-2 py-2 text-caption-1-regular text-text-tertiary">
                            {samples.length > 0 ? samples.join(" · ") : "—"}
                          </td>
                          <td className="w-56 py-2 ps-2">
                            <SelectField
                              aria-label={header}
                              size="sm"
                              value={mapped}
                              onChange={(next) => updateColumnMapping(header, next)}
                              options={mappingFieldOptions}
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <Button variant="secondary" leadingIcon={RiEyeLine} disabled={previewing} onClick={() => void handlePreview()}>
                {previewing ? t("imports.step2.previewing") : t("imports.step2.runPreview")}
              </Button>
              {previewDirty && (
                <span className="text-caption-1-medium text-status-yellow-text">{t("imports.step2.staleNotice")}</span>
              )}
            </div>

            <FormError message={wizardError} />

            {/* Preview results (first 10 rows + totals + overwrite warning) */}
            {previewResult && (
              <div className={cx("flex flex-col gap-3 border-t border-separator-border pt-4", previewDirty && "opacity-60")}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-body-semibold text-text-primary">{t("imports.step2.previewTitle")}</h3>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Chip variant="caption" color="soft">
                      {t("imports.step2.summaryTotal", { count: previewResult.rows_total })}
                    </Chip>
                    <Chip variant="caption" color="lime">
                      {t("imports.step2.summaryCreate", { count: previewResult.create_count })}
                    </Chip>
                    <Chip variant="caption" color="yellow">
                      {t("imports.step2.summaryOverwrite", { count: previewResult.overwrite_count })}
                    </Chip>
                    <Chip variant="caption" color={previewResult.error_count > 0 ? "rose" : "soft"}>
                      {t("imports.step2.summaryError", { count: previewResult.error_count })}
                    </Chip>
                  </div>
                </div>

                {/* Explicit overwrite rollback warning (docs/04 §5) */}
                {previewResult.overwrite_count > 0 ? (
                  <div
                    role="alert"
                    className="flex items-start gap-2.5 rounded-xl bg-status-yellow-background px-3.5 py-3 text-status-yellow-text"
                  >
                    <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
                    <div className="flex flex-col gap-0.5">
                      <span className="text-body-2-semibold">
                        {t("imports.step2.overwriteWarningTitle", { count: previewResult.overwrite_count })}
                      </span>
                      <p className="text-caption-1-regular">{t("imports.step2.overwriteWarningBody")}</p>
                    </div>
                  </div>
                ) : (
                  <p className="flex items-center gap-1.5 text-caption-1-regular text-text-tertiary">
                    <RiInformationLine className="size-4 shrink-0" aria-hidden />
                    {t("imports.step2.rollbackNote")}
                  </p>
                )}

                <PreviewRowsTable rows={previewResult.preview_rows} />

                {previewResult.error_count > 0 && (
                  <Checkbox isSelected={skipErrors} onChange={setSkipErrors}>
                    {t("imports.step2.skipErrorsLabel", {
                      count: previewResult.error_count,
                      valid: previewResult.valid_count,
                    })}
                  </Checkbox>
                )}

                {previewResult.valid_count === 0 && (
                  <p className="text-caption-1-medium text-text-error-primary">
                    {t("imports.step2.noValidRowsHint")}
                  </p>
                )}

                <div className="flex justify-end gap-2">
                  <Button
                    leadingIcon={RiCheckLine}
                    disabled={!canCommit || committing}
                    onClick={() => void handleCommit()}
                  >
                    {committing
                      ? t("imports.step2.committing")
                      : t("imports.step2.commit", { count: previewResult.valid_count })}
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}

        {step === 3 && commitResult && (
          <div className="flex flex-col gap-4">
            <div
              className={cx(
                "flex items-start gap-3 rounded-xl px-4 py-3",
                commitResult.status === "rolled_back"
                  ? "bg-background-primary-default text-text-secondary dark:bg-background-tertiary-default"
                  : "bg-status-lime-background text-status-lime-text",
              )}
            >
              {commitResult.status === "rolled_back" ? (
                <RiArrowGoBackLine className="mt-0.5 size-5 shrink-0" aria-hidden />
              ) : (
                <RiCheckboxCircleLine className="mt-0.5 size-5 shrink-0" aria-hidden />
              )}
              <div className="flex flex-col gap-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-body-semibold text-text-primary">
                    {commitResult.status === "rolled_back" ? t("imports.status.rolled_back") : t("imports.step3.title")}
                  </h3>
                  <Chip variant="caption" color={STATUS_CHIP[commitResult.status]}>
                    {t(`imports.status.${commitResult.status}`)}
                  </Chip>
                </div>
                <p className="text-body-2-regular">
                  {t("imports.step3.subtitle", { file: commitResult.file_name })}
                </p>
              </div>
            </div>

            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <StatTile label={t("imports.step3.created")} value={commitResult.rows_created} tone="lime" />
              <StatTile label={t("imports.step3.updated")} value={commitResult.rows_updated} tone="yellow" />
              <StatTile label={t("imports.step3.skipped")} value={commitResult.rows_skipped} tone="neutral" />
              <StatTile label={t("imports.step3.total")} value={commitResult.rows_total} tone="neutral" />
            </dl>

            {commitResult.rows_updated > 0 && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl bg-status-yellow-background px-3.5 py-2.5 text-caption-1-medium text-status-yellow-text"
              >
                <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
                <span>
                  {t("imports.step3.overwriteReminder", {
                    count: commitResult.rows_updated,
                    created: commitResult.rows_created,
                  })}
                </span>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button leadingIcon={RiUploadCloud2Line} onClick={resetWizard}>
                  {t("imports.step3.importAnother")}
                </Button>
                <ButtonLink variant="secondary" leadingIcon={RiLineChartLine} {...appLink("/analytics")}>
                  {t("imports.step3.viewAnalytics")}
                </ButtonLink>
              </div>
              {commitResult.status === "committed" && (
                <Button
                  variant="danger"
                  size="small"
                  leadingIcon={RiArrowGoBackLine}
                  onClick={() => setRollbackTarget(commitResult)}
                >
                  {t("imports.step3.rollbackNow")}
                </Button>
              )}
            </div>
          </div>
        )}
      </Panel>

      {/* --- Import Batch History & Rollback ---------------------------------------------------- */}
      <ImportHistoryPanel
        history={history}
        accounts={accountList}
        platforms={platformList}
        kind={historyKind}
        status={historyStatus}
        accountId={historyAccountId}
        offset={historyOffset}
        onKindChange={(next) => {
          setHistoryKind(next);
          setHistoryOffset(0);
        }}
        onStatusChange={(next) => {
          setHistoryStatus(next);
          setHistoryOffset(0);
        }}
        onAccountChange={(next) => {
          setHistoryAccountId(next);
          setHistoryOffset(0);
        }}
        onOffsetChange={setHistoryOffset}
        onOpenDetail={setDetailId}
        onRequestRollback={setRollbackTarget}
      />

      {/* --- Batch Detail Drawer (`GET /api/v1/imports/{id}`) with nested rollback ConfirmDelete -- */}
      <ImportDetailDrawer
        importId={detailId}
        accounts={accountList}
        platforms={platformList}
        onClose={() => setDetailId(null)}
        onConfirmRollback={executeRollback}
      />

      {/* --- Page-level Rollback Confirmation (from table row or Step 3) ------------------------ */}
      <RollbackConfirmModal
        batch={rollbackTarget}
        onClose={() => setRollbackTarget(null)}
        onConfirmRollback={executeRollback}
      />
    </>
  );
}

function RollbackConfirmModal({
  batch,
  onClose,
  onConfirmRollback,
}: {
  batch: MetricImport | null;
  onClose: () => void;
  onConfirmRollback: (batch: MetricImport) => Promise<void>;
}) {
  const { t } = useI18n();
  return (
    <ConfirmDelete
      isOpen={batch !== null}
      onClose={onClose}
      icon={RiArrowGoBackLine}
      title={t("imports.history.rollbackTitle", { file: batch?.file_name ?? "" })}
      description={
        batch && batch.rows_updated > 0
          ? t("imports.history.rollbackBody", {
              created: batch.rows_created,
              updated: batch.rows_updated,
            })
          : t("imports.history.rollbackBodyCreatedOnly", {
              created: batch?.rows_created ?? 0,
            })
      }
      confirmLabel={t("imports.history.rollbackConfirm")}
      onConfirm={async () => {
        if (!batch) return;
        await onConfirmRollback(batch);
      }}
    />
  );
}

function StatTile({ label, value, tone }: { label: string; value: number; tone: "lime" | "yellow" | "neutral" }) {
  const { locale } = useI18n();
  return (
    <div className="flex flex-col gap-0.5 rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
      <dt className="text-caption-1-regular text-text-tertiary">{label}</dt>
      <dd
        className={cx(
          "text-title-3-semibold tabular-nums",
          tone === "lime"
            ? "text-status-lime-text"
            : tone === "yellow"
              ? "text-status-yellow-text"
              : "text-text-primary",
        )}
      >
        {value.toLocaleString(locale)}
      </dd>
    </div>
  );
}

function PreviewRowsTable({ rows }: { rows: readonly ImportPreviewRow[] }) {
  const { t, locale } = useI18n();
  return (
    <div className="overflow-x-auto rounded-xl bg-background-primary-default p-3 dark:bg-background-tertiary-default">
      <table className="w-full min-w-[680px] text-body-2-regular">
        <thead>
          <tr className="text-caption-1-medium text-text-tertiary">
            <th className="py-1.5 pe-3 text-start font-medium">{t("imports.step2.rowNumber")}</th>
            <th className="px-2 py-1.5 text-start font-medium">{t("imports.step2.rowStatus")}</th>
            <th className="px-2 py-1.5 text-start font-medium">{t("imports.step2.targetLabel")}</th>
            <th className="px-2 py-1.5 text-start font-medium">{t("imports.step2.parsedValues")}</th>
            <th className="py-1.5 ps-2 text-start font-medium">{t("imports.step2.errorMessage")}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const entries = Object.entries(row.values).filter(
              ([k]) => k !== "account_id" && k !== "target_id",
            );
            return (
              <tr key={row.row_number} className="border-t border-separator-border align-top text-text-primary">
                <td className="py-2 pe-3 font-mono text-caption-1-medium text-text-tertiary tabular-nums">
                  #{row.row_number}
                </td>
                <td className="px-2 py-2 whitespace-nowrap">
                  <Chip variant="caption" color={ROW_STATUS_CHIP[row.status]}>
                    {t(`imports.rowStatus.${row.status}`)}
                  </Chip>
                </td>
                <td className="max-w-[200px] truncate px-2 py-2 text-caption-1-regular text-text-secondary">
                  {row.target_label || "—"}
                </td>
                <td className="px-2 py-2">
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-caption-1-regular">
                    {entries.map(([k, v]) => (
                      <span key={k} className="whitespace-nowrap text-text-secondary">
                        <span className="text-text-tertiary">
                          {fieldLabel(k, t)}
                          {t("common.colon")}
                        </span>
                        <span className="font-medium text-text-primary tabular-nums">
                          {formatPreviewValue(k, v, locale, t)}
                        </span>
                      </span>
                    ))}
                  </div>
                </td>
                <td className="max-w-[260px] py-2 ps-2 text-caption-1-regular text-text-error-primary">
                  {row.error || "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ImportHistoryPanel({
  history,
  accounts,
  platforms,
  kind,
  status,
  accountId,
  offset,
  onKindChange,
  onStatusChange,
  onAccountChange,
  onOffsetChange,
  onOpenDetail,
  onRequestRollback,
}: {
  history: ReturnType<typeof useImports>;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  kind: ImportKind | null;
  status: ImportStatus | null;
  accountId: string | null;
  offset: number;
  onKindChange: (value: ImportKind | null) => void;
  onStatusChange: (value: ImportStatus | null) => void;
  onAccountChange: (value: string | null) => void;
  onOffsetChange: (value: number) => void;
  onOpenDetail: (id: string) => void;
  onRequestRollback: (batch: MetricImport) => void;
}) {
  const { t, locale } = useI18n();
  const hasFilters = Boolean(kind || status || accountId);

  const kindOptions = useMemo(
    () => [
      { id: NONE, label: t("imports.history.allKinds") },
      ...IMPORT_KINDS.map((k) => ({ id: k, label: t(`imports.kind.${k}`) })),
    ],
    [t],
  );
  const statusOptions = useMemo(
    () => [
      { id: NONE, label: t("imports.history.allStatuses") },
      ...IMPORT_STATUSES.map((s) => ({ id: s, label: t(`imports.status.${s}`) })),
    ],
    [t],
  );
  const accountOptions = useMemo(
    () => [
      { id: NONE, label: t("imports.history.allAccounts") },
      ...accounts.map((a) => ({
        id: a.id,
        label: `${a.display_name} (${platformName(platforms.find((p) => p.code === a.platform_code), a.platform_code, locale)})`,
      })),
    ],
    [accounts, platforms, locale, t],
  );

  const page = Math.floor(offset / HISTORY_PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil((history.data?.total ?? 0) / HISTORY_PAGE_SIZE));

  return (
    <Panel
      title={
        <span className="flex flex-wrap items-center justify-between gap-2">
          <span>{t("imports.history.title")}</span>
          {history.data && (
            <span className="text-caption-1-regular text-text-tertiary">
              {t("imports.history.count", { count: history.data.total })}
            </span>
          )}
        </span>
      }
    >
      <p className="-mt-1 text-caption-1-regular text-text-tertiary">{t("imports.history.subtitle")}</p>

      <div className="flex flex-wrap items-center gap-2">
        <SelectField
          aria-label={t("imports.step1.kindLabel")}
          size="sm"
          className="w-40"
          value={kind ?? NONE}
          onChange={(v) => onKindChange(v === NONE ? null : (v as ImportKind))}
          options={kindOptions}
        />
        <SelectField
          aria-label={t("fields.status")}
          size="sm"
          className="w-36"
          value={status ?? NONE}
          onChange={(v) => onStatusChange(v === NONE ? null : (v as ImportStatus))}
          options={statusOptions}
        />
        <SelectField
          aria-label={t("fields.account_id")}
          size="sm"
          className="w-52"
          value={accountId ?? NONE}
          onChange={(v) => onAccountChange(v === NONE ? null : v)}
          options={accountOptions}
        />
      </div>

      {history.isPending ? (
        <Skeleton className="h-36" />
      ) : history.isError ? (
        <ErrorState error={history.error} onRetry={() => void history.refetch()} />
      ) : history.data.items.length === 0 ? (
        <EmptyState
          icon={RiFileTextLine}
          title={t(hasFilters ? "imports.history.noMatchTitle" : "imports.history.emptyTitle")}
          body={hasFilters ? undefined : t("imports.history.emptyBody")}
        />
      ) : (
        <>
          <div className={cx("overflow-x-auto rounded-xl bg-background-primary-default p-3 dark:bg-background-tertiary-default", history.isPlaceholderData && "opacity-60")}>
            <table className="w-full min-w-[660px] text-body-2-regular">
              <thead>
                <tr className="text-caption-1-medium text-text-tertiary">
                  <th className="py-1.5 pe-3 text-start font-medium">{t("imports.history.columns.createdAt")}</th>
                  <th className="px-2 py-1.5 text-start font-medium">{t("imports.history.columns.file")}</th>
                  <th className="px-2 py-1.5 text-start font-medium">{t("imports.history.columns.status")}</th>
                  <th className="px-2 py-1.5 text-start font-medium">{t("imports.history.columns.counts")}</th>
                  <th className="py-1.5 ps-2 text-end font-medium">{t("imports.history.columns.actions")}</th>
                </tr>
              </thead>
              <tbody>
                {history.data.items.map((batch) => (
                  <tr key={batch.id} className="border-t border-separator-border align-middle text-text-primary">
                    <td className="py-2 pe-3 whitespace-nowrap text-caption-1-regular text-text-tertiary">
                      {formatDateTime(batch.created_at, locale)}
                    </td>
                    <td className="px-2 py-2">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="max-w-[220px] truncate font-medium text-text-primary">{batch.file_name}</span>
                        <Chip variant="caption" color="soft">
                          {t(`imports.kind.${batch.kind}`)}
                        </Chip>
                      </span>
                    </td>
                    <td className="px-2 py-2 whitespace-nowrap">
                      <Chip variant="caption" color={STATUS_CHIP[batch.status]}>
                        {t(`imports.status.${batch.status}`)}
                      </Chip>
                    </td>
                    <td className="px-2 py-2 whitespace-nowrap text-caption-1-regular text-text-secondary tabular-nums">
                      {t("imports.history.countsSummary", {
                        total: batch.rows_total,
                        created: batch.rows_created,
                        updated: batch.rows_updated,
                      })}
                    </td>
                    <td className="py-2 ps-2 text-end">
                      <span className="inline-flex items-center justify-end gap-1.5">
                        <Button size="xs" variant="secondary" onClick={() => onOpenDetail(batch.id)}>
                          {t("imports.history.details")}
                        </Button>
                        {batch.status === "committed" && (
                          <Button
                            size="xs"
                            variant="danger"
                            leadingIcon={RiArrowGoBackLine}
                            onClick={() => onRequestRollback(batch)}
                          >
                            {t("imports.history.rollback")}
                          </Button>
                        )}
                      </span>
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
              onChange={(nextPage) => onOffsetChange((nextPage - 1) * HISTORY_PAGE_SIZE)}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="self-end"
            />
          )}
        </>
      )}
    </Panel>
  );
}

function ImportDetailDrawer({
  importId,
  accounts,
  platforms,
  onClose,
  onConfirmRollback,
}: {
  importId: string | null;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  onClose: () => void;
  onConfirmRollback: (batch: MetricImport) => Promise<void>;
}) {
  const { t, locale } = useI18n();
  const [confirmingRollback, setConfirmingRollback] = useState(false);
  const detail = useImport(importId);
  const batch = detail.data;
  const linkedAccount = batch?.account_id ? accounts.find((a) => a.id === batch.account_id) : undefined;
  const linkedPlatform = batch?.platform_code ? platforms.find((p) => p.code === batch.platform_code) : undefined;
  const mappingEntries = batch ? Object.entries(batch.mapping) : [];

  return (
    <Drawer
      isOpen={importId !== null}
      onClose={() => {
        setConfirmingRollback(false);
        onClose();
      }}
      dismissable={!confirmingRollback}
      title={t("imports.history.drawerTitle")}
      wide
      footer={
        batch && batch.status === "committed" ? (
          <Button
            variant="danger"
            size="small"
            leadingIcon={RiArrowGoBackLine}
            onClick={() => setConfirmingRollback(true)}
          >
            {t("imports.history.rollback")}
          </Button>
        ) : undefined
      }
    >
      {detail.isPending ? (
        <Skeleton className="h-48" />
      ) : detail.isError ? (
        <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />
      ) : batch ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-headline-semibold text-text-primary">{batch.file_name}</span>
            <Chip variant="caption" color="soft">
              {t(`imports.kind.${batch.kind}`)}
            </Chip>
            <Chip variant="caption" color={STATUS_CHIP[batch.status]}>
              {t(`imports.status.${batch.status}`)}
            </Chip>
          </div>

          <dl className="grid gap-3 text-body-2-regular sm:grid-cols-2">
            <div className="flex flex-col gap-0.5 sm:col-span-2">
              <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.batchId")}</dt>
              <dd className="font-mono text-caption-1-regular break-all text-text-primary">{batch.id}</dd>
            </div>
            <div className="flex flex-col gap-0.5">
              <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.platform")}</dt>
              <dd className="text-text-primary">
                {batch.platform_code ? platformName(linkedPlatform, batch.platform_code, locale) : "—"}
              </dd>
            </div>
            <div className="flex flex-col gap-0.5">
              <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.account")}</dt>
              <dd className="text-text-primary">
                {batch.account_id ? (
                  <AppLink
                    href={`/accounts/${encodeURIComponent(batch.account_id)}`}
                    onClick={onClose}
                    className="text-status-blue-text hover:underline"
                  >
                    {linkedAccount?.display_name ?? batch.account_id.slice(0, 8)}
                  </AppLink>
                ) : (
                  "—"
                )}
              </dd>
            </div>
            <div className="flex flex-col gap-0.5">
              <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.createdAt")}</dt>
              <dd className="text-text-primary">{formatDateTime(batch.created_at, locale)}</dd>
            </div>
            <div className="flex flex-col gap-0.5">
              <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.committedAt")}</dt>
              <dd className="text-text-primary">
                {batch.committed_at ? formatDateTime(batch.committed_at, locale) : "—"}
              </dd>
            </div>
            {batch.rolled_back_at && (
              <div className="flex flex-col gap-0.5">
                <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.rolledBackAt")}</dt>
                <dd className="text-text-primary">{formatDateTime(batch.rolled_back_at, locale)}</dd>
              </div>
            )}
            <div className="flex flex-col gap-0.5 sm:col-span-2">
              <dt className="text-caption-1-medium text-text-tertiary">{t("imports.history.columns.counts")}</dt>
              <dd className="tabular-nums text-text-primary">
                {t("imports.history.countsSummary", {
                  total: batch.rows_total,
                  created: batch.rows_created,
                  updated: batch.rows_updated,
                })}
              </dd>
            </div>
          </dl>

          {batch.error && (
            <div className="rounded-xl bg-status-rose-background p-3 text-body-2-regular text-status-rose-text">
              <span className="block text-caption-1-semibold">{t("imports.history.errorLabel")}</span>
              <span>{batch.error}</span>
            </div>
          )}

          <section className="flex flex-col gap-2">
            <h3 className="text-body-semibold text-text-primary">{t("imports.history.mappingHeading")}</h3>
            {mappingEntries.length === 0 ? (
              <p className="text-caption-1-regular text-text-tertiary">{t("imports.history.noMapping")}</p>
            ) : (
              <dl className="flex flex-col gap-1.5 rounded-xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default">
                {mappingEntries.map(([col, target]) => (
                  <div key={col} className="flex items-center justify-between gap-3 text-caption-1-regular">
                    <dt className="truncate font-mono text-text-secondary">{col}</dt>
                    <dd className="shrink-0 font-medium text-text-primary">{fieldLabel(target, t)}</dd>
                  </div>
                ))}
              </dl>
            )}
          </section>

          <RollbackConfirmModal
            batch={confirmingRollback ? batch : null}
            onClose={() => setConfirmingRollback(false)}
            onConfirmRollback={onConfirmRollback}
          />
        </>
      ) : null}
    </Drawer>
  );
}
