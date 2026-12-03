"use client";

import { RiSendPlaneLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { api, ApiError, errorMessage } from "@/lib/api";
import { fromLocalInput, toLocalInput } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, platformName, useAccounts, type Account, type Content, type Job, type Platform } from "@/lib/queries";

import { VARIANT_STATUS } from "../contents/labels";
import { navigate } from "../link";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { SelectField } from "../ui/select-field";

/**
 * A random UUID v4. `crypto.randomUUID()` only exists in secure contexts, and Banyan may be served
 * over plain HTTP on a LAN address; `getRandomValues` works everywhere.
 */
function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/** Accounts a job can post from: not disabled, not expired (docs/05 §7). */
function usable(account: Account): boolean {
  return account.status === "active" || account.status === "expiring";
}

/**
 * Create a publish job from the editor (docs/05 §4): which approved variants go to which accounts,
 * now or at a time. Defaults to every approved platform with its default account. The request
 * always carries an `Idempotency-Key`, one per opening of the dialog, so a double click or a retry
 * after a lost response finds the job already made instead of making a second one.
 */
export function PublishDialog({
  content,
  platforms,
  onClose,
}: {
  content: Content;
  platforms: Platform[];
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const accounts = useAccounts();
  const [key] = useState(newKey);
  const approved = content.variants.filter((v) => v.status === "approved");
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(approved.map((v) => v.platform_code)));
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [scheduled, setScheduled] = useState(false);
  const [when, setWhen] = useState(() => toLocalInput(new Date(Date.now() + 60 * 60_000)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const ordered = platforms
    .map((p) => ({ platform: p, variant: content.variants.find((v) => v.platform_code === p.code) }))
    .filter((row): row is { platform: Platform; variant: NonNullable<typeof row.variant> } => Boolean(row.variant));

  function accountsOf(code: string): Account[] {
    return (accounts.data ?? []).filter((a) => a.platform_code === code && usable(a));
  }

  /** The account picked by hand, else the platform's default, else none (the person must choose). */
  function accountFor(code: string): Account | undefined {
    const list = accountsOf(code);
    return list.find((a) => a.id === picked[code]) ?? list.find((a) => a.is_default);
  }

  const selected = ordered.filter((row) => chosen.has(row.platform.code) && row.variant.status === "approved");
  const missingAccount = selected.find((row) => !accountFor(row.platform.code));
  const whenIso = scheduled ? fromLocalInput(when) : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!selected.length || missingAccount || (scheduled && !whenIso)) return;
    setBusy(true);
    setError(null);
    try {
      const job = await api<Job>("/publish-jobs", {
        method: "POST",
        headers: { "Idempotency-Key": key },
        body: {
          content_id: content.id,
          targets: selected.map((row) => ({ platform: row.platform.code, account_id: accountFor(row.platform.code)?.id })),
          scheduled_at: whenIso,
        },
      });
      client.setQueryData(keys.job(job.id), job);
      void client.invalidateQueries({ queryKey: keys.jobsAll });
      void client.invalidateQueries({ queryKey: keys.analyticsAll });
      onClose();
      navigate(`/publish/${job.id}`);
    } catch (err) {
      // A refusal names the platform at fault (docs/09 §2); say which one.
      const code = err instanceof ApiError ? (err.details as { platform?: unknown } | undefined)?.platform : undefined;
      const message = errorMessage(err, t);
      setError(
        typeof code === "string"
          ? `${platformName(platforms.find((p) => p.code === code), code, locale)}${t("common.colon")}${message}`
          : message,
      );
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} title={t("publish.create.title")} description={t("publish.create.description")} wide>
      <form onSubmit={submit} className="flex flex-col gap-5">
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1.5 text-body-medium text-text-primary">{t("publish.create.targets")}</legend>
          {ordered.map(({ platform, variant }) => {
            const ok = variant.status === "approved";
            const list = accountsOf(platform.code);
            const account = accountFor(platform.code);
            const on = ok && chosen.has(platform.code);
            return (
              <div
                key={platform.code}
                className="flex flex-wrap items-center gap-3 rounded-xl bg-background-primary-default px-3 py-2 shadow-xs dark:bg-background-tertiary-default"
              >
                <Checkbox
                  isSelected={on}
                  isDisabled={!ok}
                  onChange={(value) =>
                    setChosen((previous) => {
                      const next = new Set(previous);
                      if (value) next.add(platform.code);
                      else next.delete(platform.code);
                      return next;
                    })
                  }
                >
                  <span className="flex items-center gap-2">
                    <PlatformMark code={platform.code} platform={platform} size="sm" />
                    {platformName(platform, platform.code, locale)}
                    {platform.risk_level === "high" && (
                      <Chip variant="caption" color="orange">
                        {t("publish.risk.high")}
                      </Chip>
                    )}
                  </span>
                </Checkbox>
                <div className="ms-auto flex min-w-[200px] items-center gap-2">
                  {!ok ? (
                    <span className="text-caption-1-regular text-text-tertiary">
                      {t("publish.create.notApproved", { status: t(VARIANT_STATUS[variant.status].label) })}
                    </span>
                  ) : list.length === 0 ? (
                    <span className="text-caption-1-regular text-text-error-primary">{t("publish.create.noAccount")}</span>
                  ) : (
                    <SelectField
                      size="sm"
                      className="w-full"
                      value={account?.id ?? null}
                      onChange={(id) => setPicked((previous) => ({ ...previous, [platform.code]: id }))}
                      options={list.map((a) => ({
                        id: a.id,
                        label: a.is_default ? `${a.display_name} · ${t("accounts.default")}` : a.display_name,
                      }))}
                      isDisabled={!on}
                    />
                  )}
                </div>
              </div>
            );
          })}
          {approved.length === 0 && <p className="text-body-2-regular text-text-tertiary">{t("publish.create.noneApproved")}</p>}
          <p className="text-caption-1-regular text-text-tertiary">{t("publish.create.manualHint")}</p>
        </fieldset>

        <div className="flex flex-col gap-2">
          <Checkbox isSelected={scheduled} onChange={setScheduled}>
            {t("publish.create.schedule")}
          </Checkbox>
          {scheduled && (
            <Input
              type="datetime-local"
              aria-label={t("publish.create.when")}
              value={when}
              onChange={setWhen}
              hint={t("publish.create.whenHint")}
              isInvalid={!whenIso}
            />
          )}
        </div>

        <FormError message={error ?? (missingAccount ? t("publish.create.chooseAccount", {
          platform: platformName(missingAccount.platform, missingAccount.platform.code, locale),
        }) : null)} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            leadingIcon={RiSendPlaneLine}
            disabled={busy || !selected.length || Boolean(missingAccount) || (scheduled && !whenIso)}
          >
            {busy ? t("common.saving") : t("publish.create.submit", { count: selected.length })}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
