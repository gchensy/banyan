"use client";

import { RiCheckLine, RiComputerLine, RiKey2Line, RiLockPasswordLine } from "@remixicon/react";
import { useState, type FormEvent } from "react";

import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage, type Schemas } from "@/lib/api";
import { MAX_PASSWORD, MIN_PASSWORD } from "@/lib/identity";
import { useI18n } from "@/lib/i18n/provider";
import { useSetupState } from "@/lib/queries";

import { appLink } from "../link";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { Skeleton } from "../ui/states";

/**
 * Change password form wired to `POST /api/v1/auth/password` (`PasswordChangeIn`).
 *
 * In desktop mode (`BANYAN_DESKTOP=1`) the shell signs the local administrator in automatically
 * without a password (docs/13 §4.1), so password changes are replaced with a clear explanation.
 */
export function PasswordForm() {
  const { t } = useI18n();
  const notify = useNotice();
  const setup = useSetupState();

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [succeeded, setSucceeded] = useState(false);

  if (setup.isPending) {
    return <Skeleton className="h-[220px]" />;
  }

  if (setup.data?.desktop) {
    return (
      <div className="flex flex-col items-start gap-3 rounded-xl bg-background-primary-default p-4 dark:bg-background-tertiary-default">
        <span className="flex size-10 items-center justify-center rounded-xl bg-status-blue-background text-status-blue-text">
          <RiComputerLine className="size-5" aria-hidden />
        </span>
        <div className="flex flex-col gap-1">
          <h3 className="text-body-semibold text-text-primary">{t("account.password.desktopTitle")}</h3>
          <p className="text-body-2-regular text-text-secondary">{t("account.password.desktopBody")}</p>
        </div>
        <ButtonLink variant="secondary" size="small" leadingIcon={RiKey2Line} {...appLink("/settings/tokens")}>
          {t("nav.tokens")}
        </ButtonLink>
      </div>
    );
  }

  const tooShort = newPassword !== "" && newPassword.length < MIN_PASSWORD;
  const tooLong = newPassword.length > MAX_PASSWORD;
  const sameAsCurrent = currentPassword !== "" && newPassword !== "" && newPassword === currentPassword;
  const mismatch = confirmPassword !== "" && confirmPassword !== newPassword;
  const incomplete = !currentPassword || !newPassword || !confirmPassword;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    setSucceeded(false);
    if (incomplete || tooShort || tooLong || sameAsCurrent || mismatch) return;

    setBusy(true);
    setError(null);
    try {
      const body: Schemas["PasswordChangeIn"] = {
        current_password: currentPassword,
        new_password: newPassword,
      };
      await api<void>("/auth/password", { method: "POST", body: body as Record<string, unknown> });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setTouched(false);
      setSucceeded(true);
      notify(t("account.password.changed"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const newPasswordHint = tooLong
    ? t("account.password.tooLong", { max: MAX_PASSWORD })
    : sameAsCurrent
      ? t("account.password.sameAsCurrent")
      : t("setup.passwordRule", { min: MIN_PASSWORD });

  return (
    <form className="flex flex-col gap-4" onSubmit={submit} noValidate>
      <p className="text-body-2-regular text-text-secondary">{t("account.password.description")}</p>

      {succeeded && (
        <p
          role="status"
          className="flex items-start gap-2 rounded-xl bg-status-lime-background px-3 py-2.5 text-body-2-medium text-status-lime-text"
        >
          <RiCheckLine className="mt-0.5 size-4 shrink-0" aria-hidden />
          {t("account.password.changedBanner")}
        </p>
      )}

      <Input
        label={t("account.password.current")}
        type="password"
        value={currentPassword}
        onChange={(value) => {
          setCurrentPassword(value);
          if (succeeded) setSucceeded(false);
          if (error) setError(null);
        }}
        autoComplete="current-password"
        maxLength={MAX_PASSWORD}
        isRequired
      />
      <Input
        label={t("account.password.next")}
        type="password"
        hint={newPasswordHint}
        isInvalid={tooShort || tooLong || sameAsCurrent}
        value={newPassword}
        onChange={(value) => {
          setNewPassword(value);
          if (succeeded) setSucceeded(false);
          if (error) setError(null);
        }}
        autoComplete="new-password"
        maxLength={MAX_PASSWORD}
        isRequired
      />
      <Input
        label={t("account.password.confirm")}
        type="password"
        hint={mismatch ? t("setup.mismatch") : undefined}
        isInvalid={mismatch}
        value={confirmPassword}
        onChange={(value) => {
          setConfirmPassword(value);
          if (succeeded) setSucceeded(false);
          if (error) setError(null);
        }}
        autoComplete="new-password"
        maxLength={MAX_PASSWORD}
        isRequired
      />

      <FormError message={error ?? (touched && incomplete ? t("account.password.incomplete") : null)} />

      <div className="flex justify-end pt-1">
        <Button type="submit" leadingIcon={RiLockPasswordLine} disabled={busy}>
          {busy ? t("account.password.submitting") : t("account.password.submit")}
        </Button>
      </div>
    </form>
  );
}
