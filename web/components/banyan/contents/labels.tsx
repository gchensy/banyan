"use client";

import { Chip } from "@/components/base/badges/chip";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import type { ContentStatus, ContentType, VariantStatus } from "@/lib/queries";
import { cx } from "@/utils/cx";

type ChipColor = "neutral" | "yellow" | "blue" | "lime" | "rose" | "cyan" | "soft";

/** docs/10 §4: `empty` grey, `draft` yellow, `valid` blue, `approved` green — always with a word too. */
export const VARIANT_STATUS: Record<VariantStatus, { label: MessageKey; color: ChipColor; dot: string }> = {
  empty: { label: "variantStatus.empty", color: "neutral", dot: "bg-foreground-icon-quaternary" },
  draft: { label: "variantStatus.draft", color: "yellow", dot: "bg-status-yellow-text" },
  valid: { label: "variantStatus.valid", color: "blue", dot: "bg-status-blue-text" },
  approved: { label: "variantStatus.approved", color: "lime", dot: "bg-status-lime-text" },
};

export const CONTENT_STATUS: Record<ContentStatus, { label: MessageKey; color: ChipColor }> = {
  draft: { label: "contentStatus.draft", color: "soft" },
  published: { label: "contentStatus.published", color: "lime" },
  archived: { label: "contentStatus.archived", color: "neutral" },
};

export const contentTypeLabel = (type: ContentType): MessageKey => `contentType.${type}`;

export function VariantStatusChip({ status }: { status: VariantStatus }) {
  const { t } = useI18n();
  const meta = VARIANT_STATUS[status];
  return (
    <Chip variant="caption" color={meta.color}>
      {t(meta.label)}
    </Chip>
  );
}

/** The coloured dot alone, for tabs and dense lists; callers put the status in words next to it. */
export function StatusDotMark({ status, className }: { status: VariantStatus; className?: string }) {
  return <span aria-hidden className={cx("inline-block size-2 shrink-0 rounded-full", VARIANT_STATUS[status].dot, className)} />;
}

export function ContentStatusChip({ status }: { status: ContentStatus }) {
  const { t } = useI18n();
  const meta = CONTENT_STATUS[status];
  return (
    <Chip variant="caption" color={meta.color}>
      {t(meta.label)}
    </Chip>
  );
}
