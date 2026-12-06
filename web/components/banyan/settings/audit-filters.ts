import { searchParams } from "@/lib/api";
import { toLocalInput } from "@/lib/format";
import type { ActorType, AuditFilter, AuditLog } from "@/lib/queries";

export type AuditFilters = Omit<AuditFilter, "limit" | "offset">;

export const NO_AUDIT_FILTERS: AuditFilters = {
  actor_type: null,
  actor_id: null,
  action: null,
  action_prefix: null,
  target_type: null,
  target_id: null,
  job_id: null,
  since: null,
  until: null,
};

export const QUICK_RANGES = [
  { id: "24h", hours: 24 },
  { id: "7d", hours: 24 * 7 },
  { id: "30d", hours: 24 * 30 },
] as const;

export type QuickRangeId = (typeof QUICK_RANGES)[number]["id"];

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID_RE.test(value);
}

export function isActorType(value: string | null): value is ActorType {
  return value === "user" || value === "agent" || value === "system";
}

/** Parse an ISO 8601 query parameter into a canonical UTC ISO string, or null when absent/invalid. */
export function parseIsoParam(raw: string | null): string | null {
  const trimmed = raw?.trim();
  if (!trimmed) return null;
  const ms = Date.parse(trimmed);
  return Number.isNaN(ms) ? null : new Date(ms).toISOString();
}

/** Format an ISO instant for `<input type="datetime-local">` in the reader's local time zone. */
export function isoToLocalInput(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : toLocalInput(date);
}

/**
 * Compute a minute-aligned UTC ISO timestamp `hours` ago so the quick-range value round-trips
 * cleanly through `<input type="datetime-local">` without sub-minute drift.
 */
export function quickRangeSince(hours: number, nowMs = Date.now()): string {
  const date = new Date(nowMs - hours * 3_600_000);
  date.setSeconds(0, 0);
  return date.toISOString();
}

/** Backend accepts inclusive `[since, until]` (`since <= until`); strictly greater is `INVALID_RANGE`. */
export function isRangeInvalid(since: string | null, until: string | null): boolean {
  if (!since || !until) return false;
  const sinceMs = Date.parse(since);
  const untilMs = Date.parse(until);
  if (Number.isNaN(sinceMs) || Number.isNaN(untilMs)) return false;
  return sinceMs > untilMs;
}

/** Read all `GET /api/v1/audit-logs` filters from a URL search string. */
export function readAuditFilters(search: string): AuditFilters {
  const query = new URLSearchParams(search);
  const rawActorType = query.get("actor_type")?.trim() || null;
  return {
    actor_type: isActorType(rawActorType) ? rawActorType : null,
    actor_id: query.get("actor_id")?.trim() || null,
    action: query.get("action")?.trim() || null,
    action_prefix: query.get("action_prefix")?.trim() || null,
    target_type: query.get("target_type")?.trim() || null,
    target_id: query.get("target_id")?.trim() || null,
    job_id: query.get("job_id")?.trim() || null,
    since: parseIsoParam(query.get("since")),
    until: parseIsoParam(query.get("until")),
  };
}

export function readAuditFiltersFromWindow(): AuditFilters {
  if (typeof window === "undefined") return NO_AUDIT_FILTERS;
  return readAuditFilters(window.location.search);
}

/** Build the `/admin/audit` URL reflecting the current filters. */
export function auditHref(filters: AuditFilters): string {
  return `/admin/audit${searchParams({ ...filters })}`;
}

export function hasAuditFilters(filters: AuditFilters): boolean {
  return Object.values(filters).some(Boolean);
}

export function auditFiltersEqual(a: AuditFilters, b: AuditFilters): boolean {
  return (
    a.actor_type === b.actor_type &&
    a.actor_id === b.actor_id &&
    a.action === b.action &&
    a.action_prefix === b.action_prefix &&
    a.target_type === b.target_type &&
    a.target_id === b.target_id &&
    a.job_id === b.job_id &&
    a.since === b.since &&
    a.until === b.until
  );
}

/**
 * Extract the related publish job UUID for bidirectional links between `/publish/[jobId]` and
 * `/admin/audit` (PR #40 writes `meta.job_id` on publish & target-metric entries; older `publish_job`
 * rows also carry it as `target_id`).
 */
export function auditJobId(entry: AuditLog): string | null {
  if (typeof entry.meta.job_id === "string" && entry.meta.job_id.trim()) {
    return entry.meta.job_id.trim();
  }
  if (entry.target_type === "publish_job" && entry.target_id?.trim()) {
    return entry.target_id.trim();
  }
  return null;
}
