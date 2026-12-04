/**
 * Isolated tab-opening policy for claimed extension tasks (Decision #2, docs/交接.md §3).
 *
 * Default ("smart"):
 *   - Immediate tasks (`Boolean(task.scheduled)` is false) open their publish tab right away.
 *   - Scheduled tasks (`Boolean(task.scheduled)` is true) send a system notification first
 *     and open the publish tab only when the user clicks it, avoiding unexpected tab pop-ups.
 *
 * Also supports "always_immediate" and "always_notify" overrides via user setting.
 */

import type { ExtensionTaskOut } from "./api.js";

export type TabOpenMode = "smart" | "always_immediate" | "always_notify";

export const DEFAULT_TAB_OPEN_MODE: TabOpenMode = "smart";

export type TabOpenAction = "open_tab" | "notify";

export interface TabOpenDecision {
  action: TabOpenAction;
  reason: "immediate" | "scheduled" | "policy_override";
}

/**
 * Determines whether a task comes from a scheduled publish.
 * Primary contract: top-level `task.scheduled` boolean (defaults to false if omitted).
 * Also checks `task.payload.scheduled` / `scheduled_at` / `trigger` defensively.
 */
export function isScheduledTask(task: ExtensionTaskOut): boolean {
  if (typeof task.scheduled === "boolean") {
    return task.scheduled;
  }
  const payload = task.payload;
  if (typeof payload.scheduled === "boolean") {
    return payload.scheduled;
  }
  if (payload.trigger === "scheduled" || payload.trigger === "background") {
    return true;
  }
  if (typeof payload.scheduled_at === "string" && payload.scheduled_at.trim().length > 0) {
    return true;
  }
  const extra = payload.extra;
  if (extra && typeof extra === "object") {
    const record = extra as Record<string, unknown>;
    if (record.scheduled === true) return true;
    if (typeof record.scheduled_at === "string" && record.scheduled_at.trim().length > 0) {
      return true;
    }
    if (record.trigger === "scheduled" || record.trigger === "background") {
      return true;
    }
  }
  return false;
}

export function decideTabOpenAction(
  task: ExtensionTaskOut,
  mode: TabOpenMode = DEFAULT_TAB_OPEN_MODE,
): TabOpenDecision {
  if (mode === "always_immediate") {
    return { action: "open_tab", reason: "policy_override" };
  }
  if (mode === "always_notify") {
    return { action: "notify", reason: "policy_override" };
  }

  if (isScheduledTask(task)) {
    return { action: "notify", reason: "scheduled" };
  }

  return { action: "open_tab", reason: "immediate" };
}
