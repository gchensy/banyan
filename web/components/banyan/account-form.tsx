"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, platformName, type Account, type Platform } from "@/lib/queries";

import { PlatformMark } from "./platform-mark";
import { FormError } from "./ui/form-error";
import { Modal } from "./ui/modal";
import { useNotice } from "./ui/notice";
import { SelectField } from "./ui/select-field";

type Fields = Pick<Account, "display_name" | "positioning" | "cadence"> & {
  handle: string;
  profile_url: string;
  avatar_url: string;
  notes: string;
};

const FIELD_NAMES = ["display_name", "handle", "profile_url", "avatar_url", "positioning", "cadence", "notes"] as const;

function initial(account: Account | null): Fields {
  return {
    display_name: account?.display_name ?? "",
    handle: account?.handle ?? "",
    profile_url: account?.profile_url ?? "",
    avatar_url: account?.avatar_url ?? "",
    positioning: account?.positioning ?? "",
    cadence: account?.cadence ?? "",
    notes: account?.notes ?? "",
  };
}

/**
 * Add a manual account, or edit one's profile. P1 accounts are manual (docs/04 §2): Banyan keeps a
 * name and a link, never a password. Editing sends only the fields that changed, so an untouched
 * profile link keeps following the handle (services/accounts.py).
 */
export function AccountForm({
  account,
  platforms,
  onClose,
}: {
  account: Account | null;
  platforms: Platform[];
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const formId = useId();
  const client = useQueryClient();
  const notify = useNotice();
  const [platform, setPlatform] = useState<string | null>(account?.platform_code ?? platforms[0]?.code ?? null);
  const [fields, setFields] = useState<Fields>(() => initial(account));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (name: keyof Fields) => (value: string) => setFields((previous) => ({ ...previous, [name]: value }));

  const current = platforms.find((p) => p.code === (account?.platform_code ?? platform));
  const nameless = !fields.display_name.trim() && !fields.handle.trim();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (nameless || !platform) {
      setError(t("accounts.form.nameRequired"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (account) {
        const before = initial(account);
        const changes = Object.fromEntries(FIELD_NAMES.filter((n) => fields[n] !== before[n]).map((n) => [n, fields[n]]));
        if (Object.keys(changes).length) {
          await api(`/accounts/${account.id}`, { method: "PATCH", body: changes });
        }
      } else {
        await api("/accounts", {
          body: {
            platform_code: platform,
            ...Object.fromEntries(FIELD_NAMES.map((n) => [n, fields[n]])),
          },
        });
      }
      await client.invalidateQueries({ queryKey: keys.accounts });
      notify(t(account ? "accounts.saved" : "accounts.created"));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      wide
      title={account ? t("accounts.form.editTitle") : t("accounts.form.addTitle")}
      description={account ? undefined : t("accounts.form.addHint")}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" form={formId} disabled={busy}>
            {account ? t("common.save") : t("accounts.add")}
          </Button>
        </div>
      }
    >
      <form id={formId} className="flex flex-col gap-4" onSubmit={submit} noValidate>
        {account ? (
          <div className="flex items-center gap-2 text-body-medium text-text-secondary">
            <PlatformMark code={account.platform_code} platform={current} size="sm" />
            {platformName(current, account.platform_code, locale)}
          </div>
        ) : (
          <SelectField
            label={t("fields.platform_code")}
            value={platform}
            onChange={setPlatform}
            options={platforms.map((p) => ({ id: p.code, label: platformName(p, p.code, locale) }))}
          />
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            label={t("fields.display_name")}
            value={fields.display_name}
            onChange={set("display_name")}
            maxLength={120}
            autoFocus
          />
          <Input
            label={t("fields.handle")}
            hint={t("accounts.form.handleHint")}
            value={fields.handle}
            onChange={set("handle")}
            maxLength={120}
            inputDir="ltr"
          />
          <Input
            label={t("fields.profile_url")}
            hint={t("accounts.form.profileUrlHint")}
            type="url"
            value={fields.profile_url}
            onChange={set("profile_url")}
            maxLength={500}
          />
          <Input
            label={t("fields.avatar_url")}
            type="url"
            value={fields.avatar_url}
            onChange={set("avatar_url")}
            maxLength={500}
          />
        </div>
        <Textarea
          label={t("fields.positioning")}
          hint={t("accounts.form.positioningHint")}
          value={fields.positioning}
          onChange={set("positioning")}
          rows={4}
          autoResize
          maxRows={10}
          maxLength={10_000}
        />
        <Input
          label={t("fields.cadence")}
          placeholder={t("accounts.form.cadencePlaceholder")}
          value={fields.cadence}
          onChange={set("cadence")}
          maxLength={200}
        />
        <Textarea
          label={t("fields.notes")}
          value={fields.notes}
          onChange={set("notes")}
          rows={3}
          autoResize
          maxRows={8}
          maxLength={10_000}
        />
        <FormError message={error} />
      </form>
    </Modal>
  );
}
