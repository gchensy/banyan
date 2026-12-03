"use client";

/**
 * Query keys and the shared reads. Every key carries all of its filter values (docs/10 §5), so a
 * changed filter is a different cache entry and a mutation can invalidate a whole family by prefix.
 */

import { useQuery } from "@tanstack/react-query";

import { api, ApiError, searchParams, type Schemas } from "./api";
import { nextPoll } from "./publish";
import type { Locale } from "./i18n/messages";

export type Me = Schemas["MeOut"];
export type Platform = Schemas["PlatformOut"];
export type Account = Schemas["AccountOut"];
export type Material = Schemas["MaterialOut"];
export type MaterialKind = Material["kind"];
export type License = Material["license"];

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
export type Snapshot = Schemas["SnapshotOut"];
export type Performance = Schemas["PerformanceOut"];
export type PerformanceWindow = Performance["window"];
export type Overview = Schemas["OverviewOut"];
export type PostMetrics = Schemas["PostMetrics"];

export type Idea = Schemas["IdeaOut"];
export type IdeaStatus = Idea["status"];
export type Bookmark = Schemas["BookmarkOut"];
export type BookmarkStatus = Bookmark["status"];

/** The board's columns in order (docs/07 §7); `dropped` is shown on request. */
export const IDEA_STATUSES: readonly IdeaStatus[] = ["inbox", "researching", "scheduled", "writing", "done", "dropped"];
export const BOOKMARK_STATUSES: readonly BookmarkStatus[] = ["inbox", "analyzed", "adapted"];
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
  materials: (filter: MaterialFilter) => ["materials", filter] as const,
  materialsAll: ["materials"] as const,
  contents: (filter: ContentFilter) => ["contents", "list", filter] as const,
  contentsAll: ["contents"] as const,
  content: (id: string) => ["contents", "one", id] as const,
  jobs: (filter: JobFilter) => ["publish-jobs", "list", filter] as const,
  jobsAll: ["publish-jobs"] as const,
  job: (id: string) => ["publish-jobs", "one", id] as const,
  metrics: (targetId: string) => ["metrics", targetId] as const,
  performance: (contentId: string, window: PerformanceWindow) => ["analytics", "performance", contentId, window] as const,
  analyticsAll: ["analytics"] as const,
  overview: ["analytics", "overview"] as const,
  ideas: (filter: IdeaFilter) => ["ideas", "list", filter] as const,
  ideasAll: ["ideas"] as const,
  bookmarks: (filter: BookmarkFilter) => ["bookmarks", "list", filter] as const,
  bookmarksAll: ["bookmarks"] as const,
  ideaContents: ["contents", "from-idea"] as const,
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

export interface MaterialFilter {
  kind: MaterialKind | null;
  tag: string;
  q: string;
  ratio: string | null;
  license: License | null;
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
  });
}

/**
 * Polled while the worker is moving a target, not while it waits for a person (`lib/publish.ts`).
 * Hidden tabs do not poll (TanStack's default `refetchIntervalInBackground: false`).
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
