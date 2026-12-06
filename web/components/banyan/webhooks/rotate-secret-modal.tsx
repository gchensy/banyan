"use client";

import { RiKey2Line } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, type Webhook, type WebhookCreated } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { MAX_WEBHOOK_SECRET, MIN_WEBHOOK_SECRET, webhookErrorMessage } from "./labels";

/**
 * Rotate a webhook's signing secret (`POST /api/v1/webhooks/{id}/rotate-secret`).
 * Leaving the custom secret blank auto-generates a new `whsec_…` secret on the server.
 */
export function RotateSecretModal({
  webhook,
  onClose,
  onRotated,
}: {
  webhook: Webhook;
  onClose: () => void;
  onRotated: (result: WebhookCreated) => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (secret.length > 0) {
      if (!secret.trim() || secret.length < MIN_WEBHOOK_SECRET || secret.length > MAX_WEBHOOK_SECRET) {
        setError(t("webhooks.form.secretLength", { min: MIN_WEBHOOK_SECRET, max: MAX_WEBHOOK_SECRET }));
        return;
      }
    }
    setBusy(true);
    setError(null);
    try {
      const body = secret.length > 0 ? { secret } : {};
      const rotated = await api<WebhookCreated>(
        `/webhooks/${encodeURIComponent(webhook.id)}/rotate-secret`,
        { method: "POST", body },
      );
      await client.invalidateQueries({ queryKey: keys.webhooksAll });
      onRotated(rotated);
    } catch (err) {
      setError(webhookErrorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("webhooks.rotate.title", { name: webhook.name })}
      description={t("webhooks.rotate.description")}
    >
      <form onSubmit={submit} className="flex flex-col gap-5" noValidate>
        <Input
          label={t("webhooks.rotate.secret")}
          hint={t("webhooks.form.secretHint")}
          placeholder={t("webhooks.form.secretPlaceholder")}
          type="password"
          autoComplete="new-password"
          inputDir="ltr"
          value={secret}
          onChange={(value) => {
            setSecret(value);
            if (error) setError(null);
          }}
          maxLength={MAX_WEBHOOK_SECRET}
          autoFocus
        />

        <FormError message={error} />

        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" leadingIcon={RiKey2Line} disabled={busy}>
            {busy ? t("webhooks.rotate.rotating") : t("webhooks.rotate.submit")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
