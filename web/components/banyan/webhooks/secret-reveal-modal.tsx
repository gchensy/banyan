"use client";

import { RiAlertLine } from "@remixicon/react";

import { Button } from "@/components/base/buttons/button";
import { useI18n } from "@/lib/i18n/provider";

import { CopyButton } from "../publish/copy-button";
import { Modal } from "../ui/modal";
import { SignatureReference } from "./signature-reference";

/**
 * One-time signing secret reveal shown right after creating a webhook or rotating its secret.
 * Kept non-dismissable on outside click / Escape (same pattern as TokenForm) so the secret is not
 * lost by accident before being copied.
 */
export function SecretRevealModal({
  webhookName,
  secret,
  reason,
  onClose,
}: {
  webhookName: string;
  secret: string;
  reason: "created" | "rotated";
  onClose: () => void;
}) {
  const { t } = useI18n();
  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t(reason === "created" ? "webhooks.secret.createdTitle" : "webhooks.secret.rotatedTitle")}
      dismissable={false}
      wide
    >
      <div className="flex flex-col gap-4">
        <p className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2.5 text-body-2-medium text-status-orange-text">
          <RiAlertLine className="mt-px size-4 shrink-0" aria-hidden />
          <span>{t("webhooks.secret.onceWarning")}</span>
        </p>

        <div className="flex flex-col gap-1.5">
          <span className="text-body-medium text-text-primary">{webhookName}</span>
          <code
            className="block rounded-xl bg-background-tertiary-default px-3 py-2.5 font-mono text-body-2-regular break-all text-text-primary select-all"
            dir="ltr"
          >
            {secret}
          </code>
          <div className="flex flex-wrap items-center gap-2">
            <CopyButton text={secret} label={t("webhooks.secret.copy")} />
          </div>
        </div>

        <SignatureReference />

        <div className="flex justify-end">
          <Button onClick={onClose}>{t("webhooks.secret.done")}</Button>
        </div>
      </div>
    </Modal>
  );
}
