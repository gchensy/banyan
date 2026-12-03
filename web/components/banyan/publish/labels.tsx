"use client";

import { Chip } from "@/components/base/badges/chip";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import type { JobStatus, TargetState } from "@/lib/queries";

type ChipColor = "neutral" | "yellow" | "blue" | "lime" | "rose" | "orange" | "cyan" | "purple" | "soft";

export const TARGET_STATE: Record<TargetState, { label: MessageKey; color: ChipColor }> = {
  pending: { label: "publish.state.pending", color: "soft" },
  validating: { label: "publish.state.validating", color: "soft" },
  filling: { label: "publish.state.filling", color: "cyan" },
  ready: { label: "publish.state.ready", color: "blue" },
  awaiting_manual: { label: "publish.state.awaiting_manual", color: "yellow" },
  submitting: { label: "publish.state.submitting", color: "cyan" },
  unknown: { label: "publish.state.unknown", color: "orange" },
  success: { label: "publish.state.success", color: "lime" },
  failed: { label: "publish.state.failed", color: "rose" },
  cancelled: { label: "publish.state.cancelled", color: "neutral" },
};

export const JOB_STATUS: Record<JobStatus, { label: MessageKey; color: ChipColor }> = {
  scheduled: { label: "publish.jobStatus.scheduled", color: "purple" },
  active: { label: "publish.jobStatus.active", color: "blue" },
  done: { label: "publish.jobStatus.done", color: "lime" },
  failed: { label: "publish.jobStatus.failed", color: "rose" },
  cancelled: { label: "publish.jobStatus.cancelled", color: "neutral" },
};

/** docs/05 §4 "取消": anything before submission. */
export const CANCELLABLE: ReadonlySet<TargetState> = new Set(["pending", "validating", "filling", "ready", "awaiting_manual"]);

/** The order target cards are grouped in on the job page: what needs a person first. */
export const STATE_ORDER: readonly TargetState[] = [
  "unknown",
  "ready",
  "awaiting_manual",
  "pending",
  "validating",
  "filling",
  "submitting",
  "failed",
  "success",
  "cancelled",
];

export function TargetStateChip({ state }: { state: TargetState }) {
  const { t } = useI18n();
  const meta = TARGET_STATE[state];
  return (
    <Chip variant="caption" color={meta.color}>
      {t(meta.label)}
    </Chip>
  );
}

export function JobStatusChip({ status }: { status: JobStatus }) {
  const { t } = useI18n();
  const meta = JOB_STATUS[status];
  return (
    <Chip variant="caption" color={meta.color}>
      {t(meta.label)}
    </Chip>
  );
}
