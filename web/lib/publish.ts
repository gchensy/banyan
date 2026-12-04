/**
 * When the publish center looks at a job again (docs/09 §5, docs/13 §1.1 resource budget). Only the
 * worker and a paired extension move a target through pending, validating, filling and submitting,
 * so those are polled every 3 s. `ready`, `awaiting_manual` and `unknown` wait on a person, so no
 * timer runs for them; instead the page refetches once on window focus while a job still has
 * non-terminal targets (catching links an extension captured in another tab) and after every action.
 * A pending target waits for either its scheduled time (prefilled 10 minutes before) or a new
 * approval, so it is looked at then, not every 3 s until then.
 */

import { TERMINAL_STATES, type Job, type JobSummary, type Target, type TargetState } from "./queries";

export const POLL_MS = 3000;
/** Channels that can submit on your behalf (`services/publishing.py:SUBMITTING_CHANNELS`, docs/05 §6). */
export const SUBMITTING_CHANNELS: ReadonlySet<string> = new Set(["mcp", "api"]);
const PREFILL_LEAD_MS = 10 * 60_000;

/**
 * Whether scheduled auto-submit may be turned on (docs/05 §6): low-risk platform, a channel that
 * can submit (mcp / api), and a scheduled time in the future. The backend enforces the same rule
 * plus human-session-only and approved variant checks.
 */
export function canAutoSubmit(
  riskLevel: string | undefined,
  channelKind: string | null | undefined,
  hasFutureSchedule: boolean,
): boolean {
  return riskLevel === "low" && Boolean(channelKind && SUBMITTING_CHANNELS.has(channelKind)) && hasFutureSchedule;
}

/** True when a target has not started prefilling and may be rescheduled (docs/05 §4, §6). */
export function isTargetReschedulable(target: Pick<Target, "state">): boolean {
  return target.state === "pending";
}
// A browser timer longer than ~24.8 days overflows; an hour keeps a far-off schedule cheap and safe.
const MAX_WAIT_MS = 60 * 60_000;
// A newly created unscheduled job leaves `pending` within a second; stop polling if it lingers waiting for review.
const FRESH_PENDING_MS = 60_000;
const MOVING: ReadonlySet<TargetState> = new Set(["pending", "validating", "filling", "submitting"]);
const ACTIVE_LIST_STATES: readonly TargetState[] = ["validating", "filling", "submitting"];

/** Back in `pending` because its variant changed: it moves again once the person approves it. */
export function waitingForReview(target: Target): boolean {
  if (target.state !== "pending") return false;
  const last = [...target.logs].reverse().find((entry) => entry.event !== "created");
  return Boolean(last && ["variant_changed", "waiting_for_review", "stale_payload"].includes(last.event));
}

/** Milliseconds until the next look, or false when only the person can move the job on. */
export function nextPoll(job: Job, now = Date.now()): number | false {
  let wait = Infinity;
  for (const target of job.targets) {
    if (!MOVING.has(target.state)) continue;
    if (target.state === "pending") {
      if (waitingForReview(target)) continue;
      const prefillAt = target.scheduled_at ? new Date(target.scheduled_at).getTime() - PREFILL_LEAD_MS : 0;
      if (prefillAt > now) {
        wait = Math.min(wait, prefillAt - now);
        continue;
      }
    }
    return POLL_MS;
  }
  return wait === Infinity ? false : Math.min(Math.max(wait, POLL_MS), MAX_WAIT_MS);
}

/** True while any target has not reached a terminal state (used for focus-refresh, never a timer). */
export function hasActiveTargets(job: Job | undefined): boolean {
  return Boolean(job?.targets.some((target) => !TERMINAL_STATES.has(target.state)));
}

/**
 * Poll the publish job list only while a visible job has targets moving in the worker or extension.
 * Idle, scheduled-for-later, and awaiting-human lists return false (0 idle CPU).
 */
export function nextListPoll(items: readonly JobSummary[] | undefined, now = Date.now()): number | false {
  if (!items?.length) return false;
  for (const job of items) {
    if (ACTIVE_LIST_STATES.some((state) => (job.states[state] ?? 0) > 0)) return POLL_MS;
    if (
      job.status === "active" &&
      !job.scheduled_at &&
      (job.states.pending ?? 0) > 0 &&
      now - new Date(job.created_at).getTime() < FRESH_PENDING_MS
    ) {
      return POLL_MS;
    }
  }
  return false;
}

/** True when any visible job in the list is still active or scheduled (for focus-refresh). */
export function hasActiveJobs(items: readonly JobSummary[] | undefined): boolean {
  return Boolean(items?.some((job) => job.status === "active" || job.status === "scheduled"));
}

/**
 * Fields the browser extension reported it could not fill (`services/publishing.py:extension_filled`
 * writes `{ unfilled: [...] }` onto the `awaiting_manual` log entry).
 */
export function unfilledFieldsOf(target: Target): string[] {
  const entry = [...target.logs].reverse().find((log) => log.event === "awaiting_manual");
  if (!entry || !entry.detail || typeof entry.detail !== "object") return [];
  const raw = (entry.detail as { unfilled?: unknown }).unfilled;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === "string" && item.length > 0);
}
