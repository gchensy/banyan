import { searchParams } from "@/lib/api";
import type { MessageKey } from "@/lib/i18n/messages";
import type { AgentRun, AgentRunFilter, AgentRunStatus } from "@/lib/queries";

import {
  auditHref,
  isRangeInvalid,
  isoToLocalInput,
  isUuid,
  NO_AUDIT_FILTERS,
  parseIsoParam,
  QUICK_RANGES,
  quickRangeSince,
  type QuickRangeId,
} from "./audit-filters";

export { isRangeInvalid, isoToLocalInput, isUuid, QUICK_RANGES, quickRangeSince, type QuickRangeId };

export type AgentRunFilters = Omit<AgentRunFilter, "limit" | "offset">;

export const NO_AGENT_RUN_FILTERS: AgentRunFilters = {
  owner_id: null,
  token_id: null,
  mcp_session_id: null,
  tool: null,
  status: null,
  since: null,
  until: null,
};

/**
 * Every MCP server tool documented in `docs/08-MCP与Agent.md` §3.2, grouped in doc order.
 * Any other tool name (e.g. a future addition or custom query) can still be entered via custom mode.
 */
export const MCP_TOOLS = [
  "get_platform_capabilities",
  "list_accounts",
  "get_account",
  "create_account",
  "update_account",
  "get_account_analytics",
  "record_account_snapshot",
  "list_contents",
  "get_content",
  "create_content",
  "update_content",
  "write_variant",
  "validate_variant",
  "prepare_publish",
  "confirm_publish",
  "cancel_publish",
  "retry_publish",
  "reschedule_publish",
  "list_publish_jobs",
  "get_publish_job",
  "get_content_performance",
  "get_history_analytics",
  "get_top_contents",
  "record_post_metrics",
  "get_topic_context",
  "suggest_topics",
  "list_reports",
  "get_report",
  "generate_report",
  "list_materials",
  "get_material",
  "list_tagsets",
  "list_hooks",
  "upload_material",
  "update_material",
  "list_ideas",
  "add_idea",
  "update_idea",
  "list_bookmarks",
  "add_bookmark",
  "update_bookmark",
  "check_channel_health",
] as const;

export const MCP_TOOL_SET: ReadonlySet<string> = new Set(MCP_TOOLS);

export const AGENT_RUN_STATUS_META: Record<
  AgentRunStatus,
  { label: MessageKey; color: "lime" | "rose" | "orange" }
> = {
  ok: { label: "agentRuns.status.ok", color: "lime" },
  error: { label: "agentRuns.status.error", color: "rose" },
  denied: { label: "agentRuns.status.denied", color: "orange" },
};

export function isAgentRunStatus(value: string | null): value is AgentRunStatus {
  return value === "ok" || value === "error" || value === "denied";
}

/** Read all `GET /api/v1/agent-runs` filters from a URL search string. */
export function readAgentRunFilters(
  search: string,
  { allowOwner = true }: { allowOwner?: boolean } = {},
): AgentRunFilters {
  const query = new URLSearchParams(search);
  const rawStatus = query.get("status")?.trim() || null;
  return {
    owner_id: allowOwner ? query.get("owner_id")?.trim() || null : null,
    token_id: query.get("token_id")?.trim() || null,
    mcp_session_id: query.get("mcp_session_id")?.trim() || null,
    tool: query.get("tool")?.trim() || null,
    status: isAgentRunStatus(rawStatus) ? rawStatus : null,
    since: parseIsoParam(query.get("since")),
    until: parseIsoParam(query.get("until")),
  };
}

export function readAgentRunFiltersFromWindow(allowOwner = true): AgentRunFilters {
  if (typeof window === "undefined") return NO_AGENT_RUN_FILTERS;
  return readAgentRunFilters(window.location.search, { allowOwner });
}

/** Build the `/settings/agent-runs` URL reflecting the current filters. */
export function agentRunsHref(filters: AgentRunFilters): string {
  return `/settings/agent-runs${searchParams({ ...filters })}`;
}

export function hasAgentRunFilters(filters: AgentRunFilters): boolean {
  return Object.values(filters).some(Boolean);
}

export function agentRunFiltersEqual(a: AgentRunFilters, b: AgentRunFilters): boolean {
  return (
    a.owner_id === b.owner_id &&
    a.token_id === b.token_id &&
    a.mcp_session_id === b.mcp_session_id &&
    a.tool === b.tool &&
    a.status === b.status &&
    a.since === b.since &&
    a.until === b.until
  );
}

/**
 * Link from an agent run to related agent entries in `/admin/audit` (admins only).
 * Subtracts `duration_ms` plus a 1-minute minute-aligned margin from `created_at` because
 * `audit_logs` are written inside the service call before `record_agent_run` persists the trace.
 */
export function agentRunAuditHref(run: AgentRun): string {
  const createdMs = Date.parse(run.created_at);
  let since: string | null = null;
  if (!Number.isNaN(createdMs)) {
    const start = new Date(createdMs - Math.max(run.duration_ms, 0) - 60_000);
    start.setSeconds(0, 0);
    since = start.toISOString();
  }
  return auditHref({
    ...NO_AUDIT_FILTERS,
    actor_type: "agent",
    actor_id: run.token_id,
    since,
  });
}

/** Format `duration_ms` compactly (`42 ms`, `1.25 s`). */
export function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "0 ms";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms >= 10_000 ? 1 : 2)} s`;
  const totalSeconds = Math.round(ms / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}m ${seconds}s`;
}
