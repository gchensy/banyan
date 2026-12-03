"use client";

import { Chip } from "@/components/base/badges/chip";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import type { BookmarkStatus, IdeaStatus } from "@/lib/queries";

type ChipColor = "neutral" | "yellow" | "blue" | "lime" | "purple" | "cyan" | "soft";

export const IDEA_STATUS: Record<IdeaStatus, { label: MessageKey; color: ChipColor }> = {
  inbox: { label: "ideas.status.inbox", color: "soft" },
  researching: { label: "ideas.status.researching", color: "cyan" },
  scheduled: { label: "ideas.status.scheduled", color: "purple" },
  writing: { label: "ideas.status.writing", color: "yellow" },
  done: { label: "ideas.status.done", color: "lime" },
  dropped: { label: "ideas.status.dropped", color: "neutral" },
};

export const BOOKMARK_STATUS: Record<BookmarkStatus, { label: MessageKey; color: ChipColor }> = {
  inbox: { label: "bookmarks.status.inbox", color: "soft" },
  analyzed: { label: "bookmarks.status.analyzed", color: "blue" },
  adapted: { label: "bookmarks.status.adapted", color: "lime" },
};

export function BookmarkStatusChip({ status }: { status: BookmarkStatus }) {
  const { t } = useI18n();
  const meta = BOOKMARK_STATUS[status];
  return (
    <Chip variant="caption" color={meta.color}>
      {t(meta.label)}
    </Chip>
  );
}

/** A 0–100 score, or nothing for an idea nobody has scored (docs/07 §7). */
export function ScoreChip({ score }: { score: number | null }) {
  const { t } = useI18n();
  if (score === null) return null;
  return (
    <Chip variant="caption" color={score >= 70 ? "lime" : score >= 40 ? "yellow" : "soft"} title={t("ideas.score")}>
      <span className="tabular-nums">{score}</span>
    </Chip>
  );
}
