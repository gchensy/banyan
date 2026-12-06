"use client";

import { RiShieldCheckLine } from "@remixicon/react";

import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

import { CopyButton } from "../publish/copy-button";
import { HMAC_SIGNATURE_FORMULA, WEBHOOK_SIGNING_HEADERS } from "./labels";

/**
 * Concise HMAC-SHA256 verification header reference (docs/09 §6). Shown inside the one-time
 * secret reveal dialog and in the webhooks side panel so integrators can verify signatures easily.
 */
export function SignatureReference({ compact = false, className }: { compact?: boolean; className?: string }) {
  const { t } = useI18n();
  return (
    <section
      className={cx(
        "flex flex-col gap-3 rounded-xl bg-background-secondary-default p-3.5 dark:bg-background-tertiary-default",
        className,
      )}
    >
      <div className="flex items-center gap-1.5 text-body-2-semibold text-text-primary">
        <RiShieldCheckLine className="size-4 shrink-0 text-foreground-icon-secondary" aria-hidden />
        <h3>{t("webhooks.signing.title")}</h3>
      </div>

      <dl className="flex flex-col gap-2">
        {WEBHOOK_SIGNING_HEADERS.map((header) => (
          <div key={header.name} className="flex flex-col gap-0.5">
            <dt className="font-mono text-caption-1-semibold text-text-primary" dir="ltr">
              {header.name}
            </dt>
            <dd className="text-caption-1-regular text-text-secondary">{t(header.description)}</dd>
          </div>
        ))}
      </dl>

      <div className="flex flex-col gap-1.5 border-t border-separator-border pt-2.5">
        <span className="text-caption-1-medium text-text-tertiary">{t("webhooks.signing.formulaLabel")}</span>
        <code
          className="block overflow-x-auto rounded-lg bg-background-primary-default px-2.5 py-2 font-mono text-caption-1-regular break-all text-text-primary select-all dark:bg-background-secondary-default"
          dir="ltr"
        >
          {HMAC_SIGNATURE_FORMULA}
        </code>
        {!compact && (
          <div className="flex justify-start">
            <CopyButton text={HMAC_SIGNATURE_FORMULA} label={t("webhooks.signing.copyFormula")} />
          </div>
        )}
      </div>
    </section>
  );
}
