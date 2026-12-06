"use client";

import {
  RiDeleteBinLine,
  RiEyeLine,
  RiEyeOffLine,
  RiKey2Line,
  RiLockLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { api, ApiError, errorMessage } from "@/lib/api";
import { formatDateTime, fromLocalInput, localTimeZoneLabel } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, type Account } from "@/lib/queries";

import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";

type AuthMode = "oauth2" | "oauth1a";

const EXPIRING_SOON_MS = 7 * 24 * 60 * 60 * 1000;

export function credentialExpiryState(expiresAt: string | null | undefined): "expired" | "expiring" | "ok" | null {
  if (!expiresAt) return null;
  const ms = new Date(expiresAt).getTime();
  if (Number.isNaN(ms)) return null;
  const diff = ms - Date.now();
  if (diff <= 0) return "expired";
  if (diff <= EXPIRING_SOON_MS) return "expiring";
  return "ok";
}

function SecretInput({
  label,
  placeholder,
  value,
  onChange,
  isRequired,
  autoFocus,
}: {
  label: string;
  placeholder?: string;
  value: string;
  onChange: (value: string) => void;
  isRequired?: boolean;
  autoFocus?: boolean;
}) {
  const { t } = useI18n();
  const [visible, setVisible] = useState(false);
  return (
    <div className="flex items-end gap-1.5">
      <Input
        className="min-w-0 flex-1"
        label={label}
        placeholder={placeholder}
        type={visible ? "text" : "password"}
        value={value}
        onChange={onChange}
        autoComplete="new-password"
        isRequired={isRequired}
        autoFocus={autoFocus}
        inputDir="ltr"
      />
      <Button
        type="button"
        variant="ghost"
        size="medium"
        iconOnly
        leadingIcon={visible ? RiEyeOffLine : RiEyeLine}
        aria-label={t(visible ? "accounts.credentials.hideSecret" : "accounts.credentials.showSecret")}
        onClick={() => setVisible((prev) => !prev)}
      />
    </div>
  );
}

/**
 * Write-only encrypted API credentials manager for X / API-capable accounts
 * (`POST /api/v1/accounts/{id}/credentials` and `DELETE /api/v1/accounts/{id}/credentials`,
 * docs/04 §2, docs/05 §5.4, docs/11 §4). Plaintext secrets are never echoed back.
 */
export function AccountCredentialsModal({
  account,
  onClose,
}: {
  account: Account;
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);

  const currentMeta = account.credential_meta ?? {};
  const existingMode =
    currentMeta.auth_mode === "oauth1a" ? "oauth1a" : currentMeta.auth_mode === "oauth2" ? "oauth2" : null;
  const existingKeys = Array.isArray(currentMeta.secret_keys)
    ? currentMeta.secret_keys.filter((k): k is string => typeof k === "string")
    : [];
  const existingLabel = typeof currentMeta.label === "string" ? currentMeta.label : "";

  const [mode, setMode] = useState<AuthMode>(() => existingMode ?? "oauth2");
  const [bearerToken, setBearerToken] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [accessTokenSecret, setAccessTokenSecret] = useState("");
  const [label, setLabel] = useState(existingLabel);
  const [expiresAt, setExpiresAt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const expiryState = credentialExpiryState(account.credential_expires_at);

  function clearSecrets() {
    setBearerToken("");
    setApiKey("");
    setApiSecret("");
    setAccessToken("");
    setAccessTokenSecret("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);

    let secret: Record<string, string>;
    let kind: "oauth" | "api_token";
    if (mode === "oauth2") {
      if (!bearerToken.trim()) {
        setError(t("accounts.credentials.incompleteOAuth2"));
        return;
      }
      kind = "oauth";
      secret = { bearer_token: bearerToken.trim() };
    } else {
      if (!apiKey.trim() || !apiSecret.trim() || !accessToken.trim() || !accessTokenSecret.trim()) {
        setError(t("accounts.credentials.incompleteOAuth1a"));
        return;
      }
      kind = "api_token";
      secret = {
        api_key: apiKey.trim(),
        api_secret: apiSecret.trim(),
        access_token: accessToken.trim(),
        access_token_secret: accessTokenSecret.trim(),
      };
    }

    const body: Record<string, unknown> = {
      kind,
      secret,
      meta: label.trim() ? { label: label.trim() } : {},
    };
    const expIso = fromLocalInput(expiresAt);
    if (expIso) body.expires_at = expIso;

    setBusy(true);
    try {
      const wasSet = account.has_credentials;
      await api<Account>(`/accounts/${encodeURIComponent(account.id)}/credentials`, {
        method: "POST",
        body,
      });
      clearSecrets();
      await client.invalidateQueries({ queryKey: keys.accounts });
      await client.invalidateQueries({ queryKey: keys.overview });
      notify(t(wasSet ? "accounts.credentials.rotated" : "accounts.credentials.saved"));
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.code === "INVALID_CREDENTIALS") {
        setError(t("accounts.credentials.invalidError"));
      } else {
        setError(errorMessage(err, t));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("accounts.credentials.title", { name: account.display_name })}
      description={t("accounts.credentials.description")}
      dismissable={!confirmDelete}
      wide
    >
        {account.has_credentials && (
          <section className="flex flex-col gap-3 rounded-2xl bg-background-secondary-default p-4 dark:bg-background-tertiary-default">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="flex items-center gap-1.5 text-body-semibold text-text-primary">
                  <RiLockLine className="size-4 text-status-lime-text" aria-hidden />
                  {t("accounts.credentials.currentTitle")}
                </span>
                {expiryState === "expired" && (
                  <Chip variant="caption" color="rose">
                    {t("accounts.credentials.expiredChip")}
                  </Chip>
                )}
                {expiryState === "expiring" && (
                  <Chip variant="caption" color="yellow">
                    {t("accounts.credentials.expiringChip")}
                  </Chip>
                )}
              </div>
              <Button
                type="button"
                variant="ghost"
                size="xs"
                leadingIcon={RiDeleteBinLine}
                className="text-text-destructive"
                disabled={busy}
                onClick={() => setConfirmDelete(true)}
              >
                {t("accounts.credentials.delete")}
              </Button>
            </div>

            <dl className="grid gap-x-4 gap-y-2 text-body-2-regular sm:grid-cols-2">
              {account.credential_kind && (
                <div className="flex flex-col gap-0.5">
                  <dt className="text-caption-1-medium text-text-tertiary">
                    {t("accounts.credentials.currentKind")}
                  </dt>
                  <dd className="text-text-primary">
                    {t(`accounts.credentials.kind.${account.credential_kind}`)}
                  </dd>
                </div>
              )}
              {existingMode && (
                <div className="flex flex-col gap-0.5">
                  <dt className="text-caption-1-medium text-text-tertiary">
                    {t("accounts.credentials.currentMode")}
                  </dt>
                  <dd className="text-text-primary">
                    {t(existingMode === "oauth1a" ? "accounts.credentials.modeOAuth1a" : "accounts.credentials.modeOAuth2")}
                  </dd>
                </div>
              )}
              {existingLabel && (
                <div className="flex flex-col gap-0.5">
                  <dt className="text-caption-1-medium text-text-tertiary">
                    {t("accounts.credentials.currentLabel")}
                  </dt>
                  <dd className="truncate text-text-primary">{existingLabel}</dd>
                </div>
              )}
              <div className="flex flex-col gap-0.5">
                <dt className="text-caption-1-medium text-text-tertiary">
                  {t("accounts.credentials.currentRotated")}
                </dt>
                <dd className="text-text-primary">
                  {account.credential_rotated_at
                    ? formatDateTime(account.credential_rotated_at, locale)
                    : t("accounts.credentials.currentNotRotated")}
                </dd>
              </div>
              <div className="flex flex-col gap-0.5">
                <dt className="text-caption-1-medium text-text-tertiary">
                  {t("accounts.credentials.currentExpires")}
                </dt>
                <dd
                  className={
                    expiryState === "expired"
                      ? "text-status-rose-text"
                      : expiryState === "expiring"
                        ? "text-status-orange-text"
                        : "text-text-primary"
                  }
                >
                  {account.credential_expires_at
                    ? formatDateTime(account.credential_expires_at, locale)
                    : t("accounts.credentials.currentNoExpiry")}
                </dd>
              </div>
            </dl>

            {existingKeys.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 border-t border-separator-border pt-2">
                <span className="text-caption-1-medium text-text-tertiary">
                  {t("accounts.credentials.currentKeys")}
                </span>
                {existingKeys.map((key) => (
                  <Chip key={key} variant="caption" color="soft" className="font-mono">
                    {key}
                  </Chip>
                ))}
              </div>
            )}
          </section>
        )}

        <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
          <h3 className="text-body-semibold text-text-primary">
            {t(account.has_credentials ? "accounts.credentials.formTitleRotate" : "accounts.credentials.formTitleSet")}
          </h3>

          <div className="flex flex-col gap-1.5">
            <span className="text-body-medium text-text-primary">{t("accounts.credentials.authModeLabel")}</span>
            <SegmentedControl
              aria-label={t("accounts.credentials.authModeLabel")}
              selectedKeys={new Set([mode])}
              onSelectionChange={(keys) => {
                const next = [...keys][0];
                if (next === "oauth2" || next === "oauth1a") {
                  setMode(next);
                  setError(null);
                }
              }}
            >
              <SegmentedControlItem id="oauth2">{t("accounts.credentials.modeOAuth2")}</SegmentedControlItem>
              <SegmentedControlItem id="oauth1a">{t("accounts.credentials.modeOAuth1a")}</SegmentedControlItem>
            </SegmentedControl>
            <p className="text-caption-1-regular text-text-tertiary">
              {t(mode === "oauth2" ? "accounts.credentials.oauth2Hint" : "accounts.credentials.oauth1aHint")}
            </p>
          </div>

          {mode === "oauth2" ? (
            <SecretInput
              label={t("accounts.credentials.bearerToken")}
              placeholder={t("accounts.credentials.bearerTokenPlaceholder")}
              value={bearerToken}
              onChange={setBearerToken}
              isRequired
              autoFocus
            />
          ) : (
            <div className="flex flex-col gap-3">
              <SecretInput
                label={t("accounts.credentials.apiKey")}
                value={apiKey}
                onChange={setApiKey}
                isRequired
                autoFocus
              />
              <SecretInput
                label={t("accounts.credentials.apiSecret")}
                value={apiSecret}
                onChange={setApiSecret}
                isRequired
              />
              <SecretInput
                label={t("accounts.credentials.accessToken")}
                value={accessToken}
                onChange={setAccessToken}
                isRequired
              />
              <SecretInput
                label={t("accounts.credentials.accessTokenSecret")}
                value={accessTokenSecret}
                onChange={setAccessTokenSecret}
                isRequired
              />
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              size="small"
              label={t("accounts.credentials.label")}
              placeholder={t("accounts.credentials.labelPlaceholder")}
              value={label}
              onChange={setLabel}
              maxLength={80}
            />
            <Input
              size="small"
              type="datetime-local"
              label={t("accounts.credentials.expiresAt")}
              hint={t("accounts.credentials.expiresAtHint", { tz: tzLabel })}
              value={expiresAt}
              onChange={setExpiresAt}
            />
          </div>

          <FormError message={error} />

          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" leadingIcon={RiKey2Line} disabled={busy}>
              {busy
                ? t("accounts.credentials.saving")
                : t(account.has_credentials ? "accounts.credentials.rotate" : "accounts.credentials.save")}
            </Button>
          </div>
        </form>

        <ConfirmDelete
          isOpen={confirmDelete}
          onClose={() => setConfirmDelete(false)}
          title={t("accounts.credentials.deleteTitle", { name: account.display_name })}
          description={t("accounts.credentials.deleteBody")}
          confirmLabel={t("common.delete")}
          onConfirm={async () => {
            await api(`/accounts/${encodeURIComponent(account.id)}/credentials`, { method: "DELETE" });
            clearSecrets();
            await client.invalidateQueries({ queryKey: keys.accounts });
            await client.invalidateQueries({ queryKey: keys.overview });
            notify(t("accounts.credentials.deleted"));
            onClose();
          }}
        />
      </Modal>
  );
}
