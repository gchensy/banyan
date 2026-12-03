/**
 * When the publish center looks at a job again (docs/09 §5, docs/13 §1.1 resource budget). Only the
 * worker moves a target through pending, validating, filling and submitting, so those are polled
 * every 3 s. `ready`, `awaiting_manual` and `unknown` change only through the person's own actions,
 * after which the page refetches once; nothing is polled for them. A pending target waits for
 * either its scheduled time (prefilled 10 minutes before) or a new approval, so it is looked at
 * then, not every 3 s until then.
 */

import type { Job, Target, TargetState } from "./queries";

export const POLL_MS = 3000;
const PREFILL_LEAD_MS = 10 * 60_000;
// A browser timer longer than ~24.8 days overflows; an hour keeps a far-off schedule cheap and safe.
const MAX_WAIT_MS = 60 * 60_000;
const MOVING: ReadonlySet<TargetState> = new Set(["pending", "validating", "filling", "submitting"]);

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
