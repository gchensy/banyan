import type { FormatCode, MetricSource, TargetState } from "@/lib/queries";

export interface ReportMetrics {
  window_kind: "d1" | "d7" | "d30" | "custom";
  captured_at: string;
  source: string;
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  saves: number | null;
  er: number | null;
  like_rate: number | null;
  comment_rate: number | null;
  save_rate: number | null;
  partial: boolean;
}

export interface ReportPublishedItem {
  target_id: string;
  job_id: string;
  content_id: string;
  content_title: string;
  content_type: string;
  format_code: FormatCode | string;
  topics: string[];
  platform_code: string;
  account_id: string;
  account_name: string;
  post_url: string | null;
  published_at: string;
  engagement: number | null;
  metrics: ReportMetrics | null;
}

export interface ReportPlatformRow {
  platform_code: string;
  posts: number;
  posts_with_er: number;
  total_engagement: number | null;
  median_er: number | null;
  followers_start: number | null;
  followers_end: number | null;
  follower_net_gain: number | null;
  followers_incomplete: boolean;
}

export interface ReportHighlight {
  target_id: string;
  content_id: string;
  content_title: string;
  platform_code: string;
  account_name: string;
  post_url: string | null;
  published_at: string;
  er: number;
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  saves: number | null;
  reasons: string[];
}

export interface ReportDueItem {
  target_id: string;
  content_id: string;
  content_title: string;
  platform_code: string;
  account_name: string;
  window_kind: "d1" | "d7" | "d30" | "custom";
  closes_at: string;
}

export interface ReportErAnomaly {
  target_id: string;
  content_id: string;
  content_title: string;
  platform_code: string;
  account_id: string;
  account_name: string;
  post_url: string | null;
  published_at: string;
  kind: "high" | "low";
  er: number;
  baseline_median_er: number;
  baseline_sample_size: number;
  ratio: number;
  window_kind: "d1" | "d7" | "d30" | "custom";
  source: MetricSource;
}

export interface ReportAccountAlert {
  account_id: string;
  platform_code: string;
  display_name: string;
  code: string;
  severity: "warning" | "critical";
  message: string;
  details: Record<string, unknown>;
}

export interface ReportScheduledIdea {
  id: string;
  title: string;
  topics: string[];
  score: number | null;
  scheduled_for: string | null;
}

export interface ReportScheduledTarget {
  target_id: string;
  job_id: string;
  content_id: string;
  content_title: string;
  platform_code: string;
  account_id: string;
  account_name: string;
  state: TargetState | string;
  scheduled_at: string | null;
}

export interface ParsedReportData {
  period_start: string;
  period_end: string;
  timezone: string;
  summary: {
    published_count: number;
    platforms_count: number;
    anomalies_count: number;
    metrics_due_count: number;
    metrics_missed_count: number;
    account_alerts_count: number;
    scheduled_ideas_count: number;
    scheduled_targets_count: number;
    best_content_title: string | null;
    best_platform: string | null;
    best_er: number | null;
  };
  published: ReportPublishedItem[];
  platforms: ReportPlatformRow[];
  highlights: {
    best: ReportHighlight | null;
    worst: ReportHighlight | null;
  };
  observations: {
    metrics_due_count: number;
    metrics_due: ReportDueItem[];
    metrics_missed_count: number;
    metrics_missed: ReportDueItem[];
    er_anomalies: ReportErAnomaly[];
    account_alerts: ReportAccountAlert[];
  };
  next_week_plan: {
    period_start: string;
    period_end: string;
    scheduled_ideas: ReportScheduledIdea[];
    scheduled_targets: ReportScheduledTarget[];
  };
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asStr(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asOptStr(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function asNum(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asOptNum(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asBool(value: unknown, fallback = false): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function asStrList(value: unknown): string[] {
  return asArray(value).filter((x): x is string => typeof x === "string");
}

function asWindowKind(value: unknown): "d1" | "d7" | "d30" | "custom" {
  return value === "d1" || value === "d7" || value === "d30" || value === "custom" ? value : "custom";
}

function asSource(value: unknown): MetricSource {
  return value === "api" || value === "mcp" || value === "import" || value === "manual" ? value : "manual";
}

function parseMetrics(raw: unknown): ReportMetrics | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  return {
    window_kind: asWindowKind(r.window_kind),
    captured_at: asStr(r.captured_at),
    source: asStr(r.source, "manual"),
    views: asOptNum(r.views),
    likes: asOptNum(r.likes),
    comments: asOptNum(r.comments),
    shares: asOptNum(r.shares),
    saves: asOptNum(r.saves),
    er: asOptNum(r.er),
    like_rate: asOptNum(r.like_rate),
    comment_rate: asOptNum(r.comment_rate),
    save_rate: asOptNum(r.save_rate),
    partial: asBool(r.partial),
  };
}

function parseHighlight(raw: unknown): ReportHighlight | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const er = asOptNum(r.er);
  if (er === null) return null;
  return {
    target_id: asStr(r.target_id),
    content_id: asStr(r.content_id),
    content_title: asStr(r.content_title),
    platform_code: asStr(r.platform_code),
    account_name: asStr(r.account_name),
    post_url: asOptStr(r.post_url),
    published_at: asStr(r.published_at),
    er,
    views: asOptNum(r.views),
    likes: asOptNum(r.likes),
    comments: asOptNum(r.comments),
    shares: asOptNum(r.shares),
    saves: asOptNum(r.saves),
    reasons: asStrList(r.reasons),
  };
}

function parseDueItem(raw: unknown): ReportDueItem {
  const r = asRecord(raw);
  return {
    target_id: asStr(r.target_id),
    content_id: asStr(r.content_id),
    content_title: asStr(r.content_title),
    platform_code: asStr(r.platform_code),
    account_name: asStr(r.account_name),
    window_kind: asWindowKind(r.window_kind),
    closes_at: asStr(r.closes_at),
  };
}

/** Safely parse `ReportOut.data` (typed as `Record<string, unknown>` in OpenAPI) into the 5-block payload. */
export function parseReportData(
  raw: Record<string, unknown>,
  fallbackStart: string,
  fallbackEnd: string,
): ParsedReportData {
  const root = asRecord(raw);
  const summary = asRecord(root.summary);
  const highlights = asRecord(root.highlights);
  const observations = asRecord(root.observations);
  const plan = asRecord(root.next_week_plan);

  return {
    period_start: asStr(root.period_start, fallbackStart),
    period_end: asStr(root.period_end, fallbackEnd),
    timezone: asStr(root.timezone, "UTC"),
    summary: {
      published_count: asNum(summary.published_count),
      platforms_count: asNum(summary.platforms_count),
      anomalies_count: asNum(summary.anomalies_count),
      metrics_due_count: asNum(summary.metrics_due_count),
      metrics_missed_count: asNum(summary.metrics_missed_count),
      account_alerts_count: asNum(summary.account_alerts_count),
      scheduled_ideas_count: asNum(summary.scheduled_ideas_count),
      scheduled_targets_count: asNum(summary.scheduled_targets_count),
      best_content_title: asOptStr(summary.best_content_title),
      best_platform: asOptStr(summary.best_platform),
      best_er: asOptNum(summary.best_er),
    },
    published: asArray(root.published).map((item) => {
      const r = asRecord(item);
      return {
        target_id: asStr(r.target_id),
        job_id: asStr(r.job_id),
        content_id: asStr(r.content_id),
        content_title: asStr(r.content_title),
        content_type: asStr(r.content_type),
        format_code: asStr(r.format_code),
        topics: asStrList(r.topics),
        platform_code: asStr(r.platform_code),
        account_id: asStr(r.account_id),
        account_name: asStr(r.account_name),
        post_url: asOptStr(r.post_url),
        published_at: asStr(r.published_at),
        engagement: asOptNum(r.engagement),
        metrics: parseMetrics(r.metrics),
      };
    }),
    platforms: asArray(root.platforms).map((row) => {
      const r = asRecord(row);
      return {
        platform_code: asStr(r.platform_code),
        posts: asNum(r.posts),
        posts_with_er: asNum(r.posts_with_er),
        total_engagement: asOptNum(r.total_engagement),
        median_er: asOptNum(r.median_er),
        followers_start: asOptNum(r.followers_start),
        followers_end: asOptNum(r.followers_end),
        follower_net_gain: asOptNum(r.follower_net_gain),
        followers_incomplete: asBool(r.followers_incomplete),
      };
    }),
    highlights: {
      best: parseHighlight(highlights.best),
      worst: parseHighlight(highlights.worst),
    },
    observations: {
      metrics_due_count: asNum(observations.metrics_due_count),
      metrics_due: asArray(observations.metrics_due).map(parseDueItem),
      metrics_missed_count: asNum(observations.metrics_missed_count),
      metrics_missed: asArray(observations.metrics_missed).map(parseDueItem),
      er_anomalies: asArray(observations.er_anomalies).map((item) => {
        const r = asRecord(item);
        return {
          target_id: asStr(r.target_id),
          content_id: asStr(r.content_id),
          content_title: asStr(r.content_title),
          platform_code: asStr(r.platform_code),
          account_id: asStr(r.account_id),
          account_name: asStr(r.account_name),
          post_url: asOptStr(r.post_url),
          published_at: asStr(r.published_at),
          kind: r.kind === "low" ? "low" : "high",
          er: asNum(r.er),
          baseline_median_er: asNum(r.baseline_median_er),
          baseline_sample_size: asNum(r.baseline_sample_size),
          ratio: asNum(r.ratio),
          window_kind: asWindowKind(r.window_kind),
          source: asSource(r.source),
        };
      }),
      account_alerts: asArray(observations.account_alerts).map((item) => {
        const r = asRecord(item);
        return {
          account_id: asStr(r.account_id),
          platform_code: asStr(r.platform_code),
          display_name: asStr(r.display_name),
          code: asStr(r.code),
          severity: r.severity === "critical" ? "critical" : "warning",
          message: asStr(r.message),
          details: asRecord(r.details),
        };
      }),
    },
    next_week_plan: {
      period_start: asStr(plan.period_start),
      period_end: asStr(plan.period_end),
      scheduled_ideas: asArray(plan.scheduled_ideas).map((item) => {
        const r = asRecord(item);
        return {
          id: asStr(r.id),
          title: asStr(r.title),
          topics: asStrList(r.topics),
          score: asOptNum(r.score),
          scheduled_for: asOptStr(r.scheduled_for),
        };
      }),
      scheduled_targets: asArray(plan.scheduled_targets).map((item) => {
        const r = asRecord(item);
        return {
          target_id: asStr(r.target_id),
          job_id: asStr(r.job_id),
          content_id: asStr(r.content_id),
          content_title: asStr(r.content_title),
          platform_code: asStr(r.platform_code),
          account_id: asStr(r.account_id),
          account_name: asStr(r.account_name),
          state: asStr(r.state),
          scheduled_at: asOptStr(r.scheduled_at),
        };
      }),
    },
  };
}

/** True when `YYYY-MM-DD` falls on a Monday (matching `resolve_period` in `services/reports.py`). */
export function isMondayDate(day: string): boolean {
  const parts = day.split("-").map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return false;
  const [y, m, d] = parts;
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay() === 1;
}

/** Return the Monday (`YYYY-MM-DD`) of the ISO week containing `day`. */
export function snapToMonday(day: string): string {
  const parts = day.split("-").map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return day;
  const [y, m, d] = parts;
  const dt = new Date(Date.UTC(y, m - 1, d));
  const dow = dt.getUTCDay();
  const offset = dow === 0 ? -6 : 1 - dow;
  dt.setUTCDate(dt.getUTCDate() + offset);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}`;
}
