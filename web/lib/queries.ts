"use client";

/**
 * Query keys and the shared reads. Every key carries all of its filter values (docs/10 §5), so a
 * changed filter is a different cache entry and a mutation can invalidate a whole family by prefix.
 */

import { useQueries, useQuery } from "@tanstack/react-query";

import { api, ApiError, searchParams, type Schemas } from "./api";
import { hasActiveJobs, hasActiveTargets, nextListPoll, nextPoll, POLL_MS } from "./publish";
import type { Locale } from "./i18n/messages";

export type Me = Schemas["MeOut"];
export type Platform = Schemas["PlatformOut"];
export type Account = Schemas["AccountOut"];
export type AccountCheck = Schemas["AccountCheckOut"];
export type AccountCollectOut = Schemas["AccountCollectOut"];
export type AccountSnapshot = Schemas["AccountSnapshotOut"];
export type AccountSnapshotIn = Schemas["AccountSnapshotIn"];
export type MetricSource = AccountSnapshot["source"];
export type AccountCard = Schemas["AccountCardOut"];
export type AccountGrowthPoint = Schemas["AccountGrowthPoint"];
export type AccountCadenceWeek = Schemas["AccountCadenceWeek"];
export type AccountAlert = Schemas["AccountAlertOut"];
export type AccountAnalyticsItem = Schemas["AccountAnalyticsItem"];
export type AccountsAnalytics = Schemas["AccountsAnalyticsOut"];
export type SingleAccountAnalytics = Schemas["SingleAccountAnalyticsOut"];
export type CredentialKind = Schemas["AccountCredentialIn"]["kind"];
export type MetricImport = Schemas["MetricImportOut"];
export type ImportKind = MetricImport["kind"];
export type ImportStatus = MetricImport["status"];
export type CsvUploadOut = Schemas["CsvUploadOut"];
export type ImportPreviewIn = Schemas["ImportPreviewIn"];
export type ImportPreviewOut = Schemas["ImportPreviewOut"];
export type ImportPreviewRow = Schemas["ImportPreviewRowOut"];
export type ImportRowStatus = ImportPreviewRow["status"];
export type ImportCommitOut = Schemas["ImportCommitOut"];
export type ImportRollbackOut = Schemas["ImportRollbackOut"];

export const METRIC_SOURCES: readonly MetricSource[] = ["api", "mcp", "import", "manual"];
export const IMPORT_KINDS: readonly ImportKind[] = ["account_snapshots", "post_metrics"];
export const IMPORT_STATUSES: readonly ImportStatus[] = ["pending", "previewed", "committed", "failed", "rolled_back"];
export type Channel = Schemas["ChannelOut"];
export type ChannelKind = Channel["kind"];
export type ChannelHealth = Channel["health_status"];
export type ChannelCreated = Schemas["ChannelCreatedOut"];
export type ChannelCheck = Schemas["ChannelCheckOut"];
export type DiscoveredTool = Schemas["DiscoveredToolOut"];
export type DiscoveredAccount = Schemas["DiscoveredAccountOut"];
export type Pairing = Schemas["PairingOut"];
export type AccountChannel = Schemas["AccountChannelOut"];
export type Material = Schemas["MaterialOut"];
export type MaterialKind = Material["kind"];
export type License = Material["license"];
export type CropPreset = Schemas["CropPresetOut"];
export type CropMeta = Schemas["CropMetaOut"];
export type MaterialCropIn = Schemas["MaterialCropIn"];
export type MaterialCropOut = Schemas["MaterialCropOut"];

export const MATERIAL_KINDS: readonly MaterialKind[] = [
  "image",
  "video",
  "audio",
  "document",
  "hook",
  "tagset",
  "template",
  "note",
];
export const TEXT_KINDS = ["hook", "tagset", "template", "note"] as const;
export type TextKind = (typeof TEXT_KINDS)[number];
export const LICENSES: readonly License[] = ["unknown", "original", "licensed", "cc0"];

export type Content = Schemas["ContentOut"];
export type ContentListItem = Schemas["ContentListItem"];
export type ContentType = Content["content_type"];
export type ContentStatus = Content["status"];
export type Variant = Schemas["VariantOut"];
export type VariantStatus = Variant["status"];
export type Validation = Schemas["ValidationOut"];
export type Issue = Schemas["IssueOut"];

export type Job = Schemas["JobOut"];
export type JobSummary = Schemas["JobSummary"];
export type JobStatus = Job["status"];
export type Target = Schemas["TargetOut"];
export type TargetState = Target["state"];
export type CalendarData = Schemas["CalendarOut"];
export type CalendarTarget = Schemas["CalendarTargetOut"];
export type CalendarIdea = Schemas["CalendarIdeaOut"];
export type Snapshot = Schemas["SnapshotOut"];
export type Performance = Schemas["PerformanceOut"];
export type PerformanceWindow = Performance["window"];
export type Overview = Schemas["OverviewOut"];
export type PostMetrics = Schemas["PostMetrics"];
export type HistoryAnalytics = Schemas["HistoryAnalyticsOut"];
export type HistoryDimension = HistoryAnalytics["dimension"];
export type ContentComparisonItem = Schemas["ContentComparisonItem"];
export type ContentPlatformCell = Schemas["ContentPlatformCell"];
export type PlatformSummaryItem = Schemas["PlatformSummaryItem"];
export type BoxplotStats = Schemas["BoxplotStats"];
export type TopicDimensionOut = Schemas["TopicDimensionOut"];
export type TopicStatsItem = Schemas["TopicStatsItem"];
export type TagStatsItem = Schemas["TagStatsItem"];
export type TopicSeriesItem = Schemas["TopicSeriesItem"];
export type TopicSeriesPoint = Schemas["TopicSeriesPoint"];
export type FormatDimensionOut = Schemas["FormatDimensionOut"];
export type FormatSummaryItem = Schemas["FormatSummaryItem"];
export type PlatformFormatCell = Schemas["PlatformFormatCell"];
export type FormatCode = FormatSummaryItem["format_code"];
export type TimeDimensionOut = Schemas["TimeDimensionOut"];
export type TimeGranularity = TimeDimensionOut["granularity"];
export type TimeTrendBucket = Schemas["TimeTrendBucket"];
export type WeekdayHourHeatmapOut = Schemas["WeekdayHourHeatmapOut"];
export type WeekdayHourCell = Schemas["WeekdayHourCell"];
export type ErAnomalyItem = Schemas["ErAnomalyItem"];
export type TopPostsOut = Schemas["TopPostsOut"];
export type TopPostItem = Schemas["TopPostItem"];

export const FORMAT_CODES: readonly FormatCode[] = ["dynamic", "article", "video", "x_thread"];

export type Idea = Schemas["IdeaOut"];
export type IdeaStatus = Idea["status"];
export type TopicSuggestIn = Schemas["TopicSuggestIn"];
export type TopicSuggestOut = Schemas["TopicSuggestOut"];
export type SuggestedTopicOut = Schemas["SuggestedTopicOut"];
export type SkippedTopicOut = Schemas["SkippedTopicOut"];
export type MatchedAccountOut = Schemas["MatchedAccountOut"];
export type Bookmark = Schemas["BookmarkOut"];
export type BookmarkStatus = Bookmark["status"];

export type ReportListItem = Schemas["ReportListItemOut"];
export type ReportSummary = Schemas["ReportSummaryOut"];
export type ReportDetail = Schemas["ReportOut"];
export type ReportGenerateIn = Schemas["ReportGenerateIn"];

/** The board's columns in order (docs/07 §7); `dropped` is shown on request. */
export const IDEA_STATUSES: readonly IdeaStatus[] = ["inbox", "researching", "scheduled", "writing", "done", "dropped"];
export const BOOKMARK_STATUSES: readonly BookmarkStatus[] = ["inbox", "analyzed", "adapted"];

export type User = Schemas["UserOut"];
export type Role = User["role"];
export type UserStatus = User["status"];
export type SignupMode = Schemas["SetupStateOut"]["signup_mode"];
export type ApiToken = Schemas["TokenOut"];
export type Scope = ApiToken["scopes"][number];
export type AuditLog = Schemas["AuditLogOut"];
export type ActorType = AuditLog["actor_type"];
export const ACTOR_TYPES: readonly ActorType[] = ["user", "agent", "system"];
export type AgentRun = Schemas["AgentRunOut"];
export type AgentRunStatus = AgentRun["status"];
export const AGENT_RUN_STATUSES: readonly AgentRunStatus[] = ["ok", "error", "denied"];
export type WordlistName = Schemas["WordlistOut"]["name"];
export type Webhook = Schemas["WebhookOut"];
export type WebhookEvent = Webhook["events"][number];
export type WebhookCreated = Schemas["WebhookCreatedOut"];
export type WebhookDelivery = Schemas["WebhookDeliveryOut"];

export const WEBHOOK_EVENTS: readonly WebhookEvent[] = [
  "publish.ready",
  "publish.success",
  "publish.failed",
  "publish.unknown",
  "account.expired",
  "metrics.collected",
  "report.generated",
];
export const WEBHOOK_TEST_EVENT = "webhook.test" as const;
export type WebhookDeliveryEvent = WebhookEvent | typeof WEBHOOK_TEST_EVENT;

export const USER_STATUSES: readonly UserStatus[] = ["pending", "active", "disabled"];
export const SCOPES: readonly Scope[] = ["read", "write", "publish", "admin"];
/**
 * What each role may hand to a token, as `actors.py` has it. Only to grey out the boxes a role
 * cannot tick; the server checks again (422 INVALID_SCOPES) and a token never exceeds its owner's role.
 */
export const ROLE_SCOPES: Record<Role, readonly Scope[]> = {
  admin: SCOPES,
  member: ["read", "write", "publish"],
};
export const WORDLISTS: readonly WordlistName[] = ["sensitive", "commercial"];
/** Bookmarks can come from platforms Banyan does not publish to (docs/07 §8). */
export const OTHER_PLATFORM = "other";

export const JOB_STATUSES: readonly JobStatus[] = ["scheduled", "active", "done", "failed", "cancelled"];
/** Nothing more happens to these without a new job or a retry (docs/03 §5.4). */
export const TERMINAL_STATES: ReadonlySet<TargetState> = new Set(["success", "failed", "cancelled"]);

export const CONTENT_TYPES: readonly ContentType[] = ["dynamic", "article", "video"];
export const CONTENT_STATUSES: readonly ContentStatus[] = ["draft", "published", "archived"];

export const keys = {
  me: ["auth", "me"] as const,
  setup: ["auth", "setup"] as const,
  platforms: ["platforms"] as const,
  accounts: ["accounts"] as const,
  account: (id: string) => ["accounts", "one", id] as const,
  accountSnapshotsAll: ["account-snapshots"] as const,
  accountSnapshotsAccount: (accountId: string) => ["account-snapshots", accountId] as const,
  accountSnapshots: (accountId: string, filter: AccountSnapshotFilter) => ["account-snapshots", accountId, filter] as const,
  channels: ["channels"] as const,
  channel: (id: string) => ["channels", "one", id] as const,
  accountChannelsAll: ["account-channels"] as const,
  accountChannels: (accountId: string) => ["account-channels", accountId] as const,
  materials: (filter: MaterialFilter) => ["materials", filter] as const,
  material: (id: string) => ["materials", "one", id] as const,
  derivedMaterials: (sourceId: string) => ["materials", "derived", sourceId] as const,
  materialsAll: ["materials"] as const,
  cropPresets: ["crop-presets"] as const,
  contents: (filter: ContentFilter) => ["contents", "list", filter] as const,
  contentsAll: ["contents"] as const,
  content: (id: string) => ["contents", "one", id] as const,
  jobs: (filter: JobFilter) => ["publish-jobs", "list", filter] as const,
  jobsAll: ["publish-jobs"] as const,
  job: (id: string) => ["publish-jobs", "one", id] as const,
  calendarAll: ["calendar"] as const,
  calendar: (filter: CalendarFilter) => ["calendar", filter] as const,
  metricsAll: ["metrics"] as const,
  metrics: (targetId: string) => ["metrics", targetId] as const,
  performance: (contentId: string, window: PerformanceWindow) => ["analytics", "performance", contentId, window] as const,
  accountsAnalytics: (filter: AccountsAnalyticsFilter) => ["analytics", "accounts", filter] as const,
  singleAccountAnalytics: (accountId: string, filter: SingleAccountAnalyticsFilter) =>
    ["analytics", "account", accountId, filter] as const,
  historyAnalytics: (filter: HistoryAnalyticsFilter) => ["analytics", "history", filter] as const,
  analyticsAll: ["analytics"] as const,
  overview: ["analytics", "overview"] as const,
  reportsAll: ["reports"] as const,
  reports: (filter: ReportListFilter) => ["reports", "list", filter] as const,
  report: (id: string) => ["reports", "one", id] as const,
  importsAll: ["imports"] as const,
  imports: (filter: ImportListFilter) => ["imports", "list", filter] as const,
  importOne: (id: string) => ["imports", "one", id] as const,
  ideas: (filter: IdeaFilter) => ["ideas", "list", filter] as const,
  ideasAll: ["ideas"] as const,
  bookmarks: (filter: BookmarkFilter) => ["bookmarks", "list", filter] as const,
  bookmarksAll: ["bookmarks"] as const,
  ideaContents: ["contents", "from-idea"] as const,
  tokens: (all: boolean) => ["api-tokens", all] as const,
  tokensAll: ["api-tokens"] as const,
  wordlist: (name: WordlistName) => ["wordlists", name] as const,
  users: (filter: UserFilter) => ["users", "list", filter] as const,
  usersAll: ["users"] as const,
  everyone: ["users", "everyone"] as const,
  pendingUsers: ["users", "pending"] as const,
  auditLogs: (filter: AuditFilter) => ["audit-logs", filter] as const,
  agentRunsAll: ["agent-runs"] as const,
  agentRuns: (filter: AgentRunFilter) => ["agent-runs", "list", filter] as const,
  agentRun: (id: string) => ["agent-runs", "one", id] as const,
  webhooksAll: ["webhooks"] as const,
  webhooks: (filter: WebhookFilter) => ["webhooks", "list", filter] as const,
  webhookDeliveriesAll: (webhookId: string) => ["webhooks", "deliveries", webhookId] as const,
  webhookDeliveries: (webhookId: string, filter: WebhookDeliveryFilter) =>
    ["webhooks", "deliveries", webhookId, filter] as const,
};

/** The signed-in person, or null when there is no valid session. */
export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async () => {
      try {
        return await api<Me>("/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useSetupState() {
  return useQuery({
    queryKey: keys.setup,
    queryFn: () => api<Schemas["SetupStateOut"]>("/auth/setup"),
    retry: false,
  });
}

/** The capability registry changes only with a new release, so it is fetched once per visit. */
export function usePlatforms() {
  return useQuery({
    queryKey: keys.platforms,
    queryFn: () => api<Platform[]>("/platforms"),
    staleTime: Infinity,
  });
}

export function platformName(platform: Platform | undefined, code: string, locale: Locale): string {
  if (!platform) return code;
  return locale === "zh-CN" ? platform.name_zh : platform.name_en;
}

/** The page size limit of every list endpoint (docs/09 §1). */
const MAX_LIMIT = 100;

/**
 * All of a person's accounts. A page holds at most 100 and accounts are few, so this walks the pages
 * instead of making the account screen paginate.
 */
export function useAccounts() {
  return useQuery({
    queryKey: keys.accounts,
    queryFn: async ({ signal }) => {
      const items: Account[] = [];
      for (let offset = 0; ; offset += MAX_LIMIT) {
        const page = await api<Schemas["Page_AccountOut_"]>(
          `/accounts${searchParams({ limit: MAX_LIMIT, offset })}`,
          { signal },
        );
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) return items;
      }
    },
  });
}

/** Channels visible to the caller: built-in manual, their own, and shared ones (docs/09 §2). */
export function useChannels() {
  return useQuery({
    queryKey: keys.channels,
    queryFn: ({ signal }) => api<Channel[]>("/channels", { signal }),
  });
}

/**
 * One channel, optionally polled while a pairing dialog is open and waiting for the browser
 * extension to connect (stops immediately when `poll` flips false, on error, or on unmount).
 */
export function useChannel(
  id: string | null,
  { enabled = true, poll = false }: { enabled?: boolean; poll?: boolean } = {},
) {
  return useQuery({
    queryKey: keys.channel(id ?? ""),
    enabled: Boolean(id) && enabled,
    queryFn: ({ signal }) => api<Channel>(`/channels/${encodeURIComponent(id ?? "")}`, { signal }),
    refetchInterval: (query) => (poll && !query.state.error ? POLL_MS : false),
  });
}

/** Channel links for one account (default publish/collect flags + channel metadata). */
export function useAccountChannels(accountId: string | null) {
  return useQuery({
    queryKey: keys.accountChannels(accountId ?? ""),
    enabled: Boolean(accountId),
    queryFn: ({ signal }) => api<AccountChannel[]>(`/accounts/${encodeURIComponent(accountId ?? "")}/channels`, { signal }),
  });
}

/**
 * Channel links across all of a person's accounts. The backend lists links per account
 * (`GET /accounts/{id}/channels`), and accounts are few, so this reads them in parallel and
 * indexes the result both by account id and by channel id.
 */
export function useAllAccountChannels(accounts: readonly Account[] | undefined) {
  const list = accounts ?? [];
  return useQueries({
    queries: list.map((account) => ({
      queryKey: keys.accountChannels(account.id),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api<AccountChannel[]>(`/accounts/${encodeURIComponent(account.id)}/channels`, { signal }),
    })),
    combine: (results) => {
      const byAccount = new Map<string, AccountChannel[]>();
      const byChannel = new Map<string, AccountChannel[]>();
      const all: AccountChannel[] = [];
      list.forEach((account, index) => {
        const links = results[index]?.data ?? [];
        byAccount.set(account.id, links);
        for (const link of links) {
          all.push(link);
          const group = byChannel.get(link.channel.id);
          if (group) group.push(link);
          else byChannel.set(link.channel.id, [link]);
        }
      });
      return {
        data: all,
        byAccount,
        byChannel,
        isPending: results.some((r) => r.isPending),
        isFetching: results.some((r) => r.isFetching),
        isError: results.some((r) => r.isError),
        error: results.find((r) => r.isError)?.error ?? null,
        refetch: () => Promise.all(results.map((r) => r.refetch())),
      };
    },
  });
}

export interface MaterialFilter {
  kind: MaterialKind | null;
  tag: string;
  q: string;
  ratio: string | null;
  license: License | null;
  source_material_id?: string | null;
  limit: number;
  offset: number;
}

export function useMaterials(filter: MaterialFilter) {
  return useQuery({
    queryKey: keys.materials(filter),
    queryFn: ({ signal }) =>
      api<Schemas["Page_MaterialOut_"]>(`/materials${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

/** One material by id, used to resolve source provenance links without re-scanning lists. */
export function useMaterial(id: string | null) {
  return useQuery({
    queryKey: keys.material(id ?? ""),
    enabled: Boolean(id),
    queryFn: ({ signal }) => api<Material>(`/materials/${encodeURIComponent(id ?? "")}`, { signal }),
    retry: false,
  });
}

/** Derived cropped materials created from a given source image (`GET /materials?source_material_id=`). */
export function useDerivedMaterials(sourceId: string | null) {
  return useQuery({
    queryKey: keys.derivedMaterials(sourceId ?? ""),
    enabled: Boolean(sourceId),
    queryFn: ({ signal }) =>
      api<Schemas["Page_MaterialOut_"]>(
        `/materials${searchParams({ source_material_id: sourceId, limit: MAX_LIMIT, offset: 0 })}`,
        { signal },
      ),
  });
}

/** Recommended aspect-ratio crop presets aligned with the platform registry (docs/07 §3.1). */
export function useCropPresets() {
  return useQuery({
    queryKey: keys.cropPresets,
    queryFn: ({ signal }) => api<CropPreset[]>("/materials/crop-presets", { signal }),
    staleTime: Infinity,
  });
}

export interface ContentFilter {
  status: ContentStatus | null;
  content_type: ContentType | null;
  platform: string | null;
  q: string;
  limit: number;
  offset: number;
}

export function useContents(filter: ContentFilter) {
  return useQuery({
    queryKey: keys.contents(filter),
    queryFn: ({ signal }) =>
      api<Schemas["Page_ContentListItem_"]>(`/contents${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

/** One content with all of its variants: the editor's source of truth between saves. */
export function useContent(id: string) {
  return useQuery({
    queryKey: keys.content(id),
    queryFn: ({ signal }) => api<Content>(`/contents/${encodeURIComponent(id)}`, { signal }),
  });
}

export interface JobFilter {
  status: JobStatus | null;
  content_id: string | null;
  limit: number;
  offset: number;
}

export function useJobs(filter: JobFilter) {
  return useQuery({
    queryKey: keys.jobs(filter),
    queryFn: ({ signal }) => api<Schemas["Page_JobSummary_"]>(`/publish-jobs${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
    refetchInterval: (query) => {
      if (query.state.error || !query.state.data) return false;
      return nextListPoll(query.state.data.items);
    },
    refetchOnWindowFocus: (query) => hasActiveJobs(query.state.data?.items),
  });
}

/**
 * Polled while the worker or extension is moving a target, not while it waits for a person
 * (`lib/publish.ts`). Hidden tabs do not poll (TanStack's default `refetchIntervalInBackground: false`);
 * returning to the tab refetches once while targets are non-terminal so extension-captured links appear.
 */
export function useJob(id: string) {
  return useQuery({
    queryKey: keys.job(id),
    queryFn: ({ signal }) => api<Job>(`/publish-jobs/${encodeURIComponent(id)}`, { signal }),
    refetchInterval: (query) => {
      const job = query.state.data;
      if (query.state.error || !job) return false;
      return nextPoll(job);
    },
    refetchOnWindowFocus: (query) => hasActiveTargets(query.state.data),
  });
}

export interface CalendarFilter {
  start: string;
  end: string;
  platform: string | null;
  account_id: string | null;
  state: TargetState | null;
  include_cancelled: boolean;
  include_ideas: boolean;
}

/** Scheduled & published targets plus scheduled ideas in half-open `[start, end)` (docs/09 §2). */
export function useCalendar(filter: CalendarFilter) {
  return useQuery({
    queryKey: keys.calendar(filter),
    queryFn: ({ signal }) =>
      api<CalendarData>(
        `/calendar${searchParams({
          start: filter.start,
          end: filter.end,
          platform: filter.platform,
          account_id: filter.account_id,
          state: filter.state,
          include_cancelled: filter.include_cancelled,
          include_ideas: filter.include_ideas,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

export function useTargetMetrics(targetId: string) {
  return useQuery({
    queryKey: keys.metrics(targetId),
    queryFn: ({ signal }) => api<Snapshot[]>(`/posts/${encodeURIComponent(targetId)}/metrics`, { signal }),
  });
}

export function usePerformance(contentId: string, window: PerformanceWindow) {
  return useQuery({
    queryKey: keys.performance(contentId, window),
    queryFn: ({ signal }) =>
      api<Performance>(
        `/analytics/contents/${encodeURIComponent(contentId)}/performance${searchParams({ window })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

export function useOverview() {
  return useQuery({
    queryKey: keys.overview,
    queryFn: ({ signal }) => api<Overview>("/analytics/overview", { signal }),
  });
}

export interface HistoryAnalyticsFilter {
  dimension?: HistoryDimension;
  window: PerformanceWindow;
  granularity: TimeGranularity;
  platform?: string | null;
  account_id?: string | null;
  since?: string | null;
  until?: string | null;
  days?: number | null;
}

/** 5-dimension history analytics (`GET /api/v1/analytics/history`, docs/06 §4). */
export function useHistoryAnalytics(
  filter: HistoryAnalyticsFilter,
  { enabled = true }: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: keys.historyAnalytics(filter),
    enabled,
    queryFn: ({ signal }) =>
      api<HistoryAnalytics>(
        `/analytics/history${searchParams({
          dimension: filter.dimension ?? "all",
          window: filter.window,
          granularity: filter.granularity,
          platform: filter.platform,
          account_id: filter.account_id,
          since: filter.since,
          until: filter.until,
          days: filter.since || filter.until ? null : filter.days,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

export interface ReportListFilter {
  since?: string | null;
  until?: string | null;
  limit: number;
  offset: number;
}

/** Paginated weekly reports (`GET /api/v1/reports`, docs/06 §6). */
export function useReports(filter: ReportListFilter, { enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: keys.reports(filter),
    enabled,
    queryFn: ({ signal }) =>
      api<Schemas["Page_ReportListItemOut_"]>(
        `/reports${searchParams({
          since: filter.since,
          until: filter.until,
          limit: filter.limit,
          offset: filter.offset,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

/** One weekly report detail (`GET /api/v1/reports/{id}`, docs/06 §6). */
export function useReport(id: string | null) {
  return useQuery({
    queryKey: keys.report(id ?? ""),
    enabled: Boolean(id),
    queryFn: ({ signal }) => api<ReportDetail>(`/reports/${encodeURIComponent(id ?? "")}`, { signal }),
    retry: false,
  });
}

/** One account by id (`GET /api/v1/accounts/{id}`). */
export function useAccount(id: string | null) {
  return useQuery({
    queryKey: keys.account(id ?? ""),
    enabled: Boolean(id),
    queryFn: ({ signal }) => api<Account>(`/accounts/${encodeURIComponent(id ?? "")}`, { signal }),
    retry: false,
  });
}

export interface AccountSnapshotFilter {
  since?: string | null;
  until?: string | null;
  source?: MetricSource | null;
  limit: number;
  offset: number;
}

/** Snapshot history for one account (`GET /api/v1/accounts/{id}/snapshots`). */
export function useAccountSnapshots(accountId: string | null, filter: AccountSnapshotFilter) {
  return useQuery({
    queryKey: keys.accountSnapshots(accountId ?? "", filter),
    enabled: Boolean(accountId),
    queryFn: ({ signal }) =>
      api<Schemas["Page_AccountSnapshotOut_"]>(
        `/accounts/${encodeURIComponent(accountId ?? "")}/snapshots${searchParams({
          since: filter.since,
          until: filter.until,
          source: filter.source,
          limit: filter.limit,
          offset: filter.offset,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

export interface AccountsAnalyticsFilter {
  account_ids?: readonly string[] | null;
  platform?: string | null;
  days?: number;
  since?: string | null;
  until?: string | null;
}

/** Multi-account growth curves, comparison cards, weekly cadence, and anomaly alerts (`GET /api/v1/analytics/accounts`). */
export function useAccountsAnalytics(
  filter: AccountsAnalyticsFilter,
  { enabled = true }: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: keys.accountsAnalytics(filter),
    enabled,
    queryFn: ({ signal }) =>
      api<AccountsAnalytics>(
        `/analytics/accounts${searchParams({
          account_ids: filter.account_ids && filter.account_ids.length > 0 ? filter.account_ids : null,
          platform: filter.platform,
          days: filter.since || filter.until ? null : filter.days,
          since: filter.since,
          until: filter.until,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

export interface SingleAccountAnalyticsFilter {
  days?: number;
  since?: string | null;
  until?: string | null;
}

/** Single-account growth curve, 30d card, weekly cadence, and anomaly alerts (`GET /api/v1/accounts/{id}/analytics`). */
export function useSingleAccountAnalytics(accountId: string | null, filter: SingleAccountAnalyticsFilter) {
  return useQuery({
    queryKey: keys.singleAccountAnalytics(accountId ?? "", filter),
    enabled: Boolean(accountId),
    queryFn: ({ signal }) =>
      api<SingleAccountAnalytics>(
        `/accounts/${encodeURIComponent(accountId ?? "")}/analytics${searchParams({
          days: filter.since || filter.until ? null : filter.days,
          since: filter.since,
          until: filter.until,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

export interface ImportListFilter {
  kind: ImportKind | null;
  status: ImportStatus | null;
  account_id: string | null;
  limit: number;
  offset: number;
}

/** Paginated CSV import batch history (`GET /api/v1/imports`). */
export function useImports(filter: ImportListFilter) {
  return useQuery({
    queryKey: keys.imports(filter),
    queryFn: ({ signal }) =>
      api<Schemas["Page_MetricImportOut_"]>(
        `/imports${searchParams({
          kind: filter.kind,
          status: filter.status,
          account_id: filter.account_id,
          limit: filter.limit,
          offset: filter.offset,
        })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}

/** One CSV import batch detail (`GET /api/v1/imports/{id}`). */
export function useImport(importId: string | null) {
  return useQuery({
    queryKey: keys.importOne(importId ?? ""),
    enabled: Boolean(importId),
    queryFn: ({ signal }) => api<MetricImport>(`/imports/${encodeURIComponent(importId ?? "")}`, { signal }),
  });
}

export interface IdeaFilter {
  status: IdeaStatus | null;
  topic: string;
  q: string;
}

/**
 * Every idea that matches, for the board. A page holds at most 100 and the board shows them all at
 * once, so this walks the pages; ideas are few.
 */
export function useIdeas(filter: IdeaFilter) {
  return useQuery({
    queryKey: keys.ideas(filter),
    queryFn: async ({ signal }) => {
      const items: Idea[] = [];
      for (let offset = 0; ; offset += MAX_LIMIT) {
        const page = await api<Schemas["Page_IdeaOut_"]>(
          `/ideas${searchParams({ ...filter, limit: MAX_LIMIT, offset })}`,
          { signal },
        );
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) return items;
      }
    },
    placeholderData: (previous) => previous,
  });
}

/** The first few ideas in one column, best score first (the overview's "next topic" card). */
export function useTopIdeas(status: IdeaStatus, limit: number) {
  return useQuery({
    queryKey: ["ideas", "top", status, limit] as const,
    queryFn: ({ signal }) => api<Schemas["Page_IdeaOut_"]>(`/ideas${searchParams({ status, limit })}`, { signal }),
  });
}

export interface BookmarkFilter {
  status: BookmarkStatus | null;
  platform: string | null;
  topic: string;
  q: string;
  limit: number;
  offset: number;
}

export function useBookmarks(filter: BookmarkFilter) {
  return useQuery({
    queryKey: keys.bookmarks(filter),
    queryFn: ({ signal }) => api<Schemas["Page_BookmarkOut_"]>(`/bookmarks${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

/** The contents written from an idea, for the board to show which contents each idea became. */
export function useIdeaContents() {
  return useQuery({
    queryKey: keys.ideaContents,
    queryFn: async ({ signal }) => {
      const items: ContentListItem[] = [];
      for (let offset = 0; ; offset += MAX_LIMIT) {
        const page = await api<Schemas["Page_ContentListItem_"]>(
          `/contents${searchParams({ from_idea: true, limit: MAX_LIMIT, offset })}`,
          { signal },
        );
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) return items;
      }
    },
  });
}

/** Your API tokens, newest first; an administrator may ask for everyone's (docs/09 §2). */
export function useTokens(all: boolean) {
  return useQuery({
    queryKey: keys.tokens(all),
    queryFn: ({ signal }) => api<ApiToken[]>(`/api-tokens${searchParams({ all: all || null })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

export function useWordlist(name: WordlistName) {
  return useQuery({
    queryKey: keys.wordlist(name),
    queryFn: ({ signal }) => api<Schemas["WordlistOut"]>(`/wordlists/${name}`, { signal }),
  });
}

export interface UserFilter {
  status: UserStatus | null;
  limit: number;
  offset: number;
}

export function useUsers(filter: UserFilter) {
  return useQuery({
    queryKey: keys.users(filter),
    queryFn: ({ signal }) => api<Schemas["Page_UserOut_"]>(`/users${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

/**
 * Every user, for putting names on ids (audit actors and targets, other people's tokens). Admins
 * only. People on one instance are few, so this walks the pages.
 */
export function useEveryone(enabled: boolean) {
  return useQuery({
    queryKey: keys.everyone,
    enabled,
    queryFn: async ({ signal }) => {
      const items: User[] = [];
      for (let offset = 0; ; offset += MAX_LIMIT) {
        const page = await api<Schemas["Page_UserOut_"]>(`/users${searchParams({ limit: MAX_LIMIT, offset })}`, { signal });
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) return items;
      }
    },
    staleTime: 60_000,
  });
}

/**
 * How many sign-ups wait for approval, for the badge in the sidebar. Read once per visit, after
 * changes to users and whenever the users screen opens (`fresh`), never on a timer (docs/13 §1.1).
 */
export function usePendingUsers(enabled: boolean, { fresh = false }: { fresh?: boolean } = {}) {
  return useQuery({
    queryKey: keys.pendingUsers,
    enabled,
    refetchOnMount: fresh ? "always" : true,
    queryFn: ({ signal }) =>
      api<Schemas["Page_UserOut_"]>(`/users${searchParams({ status: "pending", limit: 1 })}`, { signal }),
    select: (page) => page.total,
    staleTime: 60_000,
  });
}

export interface AuditFilter {
  actor_type: ActorType | null;
  actor_id: string | null;
  action: string | null;
  action_prefix: string | null;
  target_type: string | null;
  target_id: string | null;
  job_id: string | null;
  since: string | null;
  until: string | null;
  limit: number;
  offset: number;
}

export function useAuditLogs(filter: AuditFilter, { enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: keys.auditLogs(filter),
    enabled,
    queryFn: ({ signal }) => api<Schemas["Page_AuditLogOut_"]>(`/audit-logs${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

export interface AgentRunFilter {
  owner_id: string | null;
  token_id: string | null;
  mcp_session_id: string | null;
  tool: string | null;
  status: AgentRunStatus | null;
  since: string | null;
  until: string | null;
  limit: number;
  offset: number;
}

/**
 * Paginated MCP / agent tool invocation traces (`GET /api/v1/agent-runs`, docs/08 §3.1, docs/09 §2).
 * Members see their own runs; administrators see all runs and may narrow by `owner_id`.
 */
export function useAgentRuns(filter: AgentRunFilter, { enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: keys.agentRuns(filter),
    enabled,
    queryFn: ({ signal }) => api<Schemas["Page_AgentRunOut_"]>(`/agent-runs${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

/** One agent run trace by id (`GET /api/v1/agent-runs/{id}`). */
export function useAgentRun(id: string | null) {
  return useQuery({
    queryKey: keys.agentRun(id ?? ""),
    enabled: Boolean(id),
    queryFn: ({ signal }) => api<AgentRun>(`/agent-runs/${encodeURIComponent(id ?? "")}`, { signal }),
    retry: false,
  });
}

export interface WebhookFilter {
  enabled: boolean | null;
  limit: number;
  offset: number;
}

/** Outbound webhooks configured for this instance (docs/09 §6, admins only). */
export function useWebhooks(filter: WebhookFilter) {
  return useQuery({
    queryKey: keys.webhooks(filter),
    queryFn: ({ signal }) => api<Schemas["Page_WebhookOut_"]>(`/webhooks${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}

export interface WebhookDeliveryFilter {
  event: string | null;
  success: boolean | null;
  limit: number;
  offset: number;
}

/** Paginated delivery attempts for one webhook, newest first (docs/09 §6). */
export function useWebhookDeliveries(webhookId: string | null, filter: WebhookDeliveryFilter) {
  return useQuery({
    queryKey: keys.webhookDeliveries(webhookId ?? "", filter),
    enabled: Boolean(webhookId),
    queryFn: ({ signal }) =>
      api<Schemas["Page_WebhookDeliveryOut_"]>(
        `/webhooks/${encodeURIComponent(webhookId ?? "")}/deliveries${searchParams({ ...filter })}`,
        { signal },
      ),
    placeholderData: (previous) => previous,
  });
}
