"use client";

import {
  RiArrowRightUpLine,
  RiCheckLine,
  RiCheckboxCircleLine,
  RiCloseCircleLine,
  RiCloseLine,
  RiFileCopyLine,
  RiFilter3Line,
  RiFilterOffLine,
  RiForbidLine,
  RiHistoryLine,
  RiKey2Line,
  RiRefreshLine,
  RiRobot2Line,
} from "@remixicon/react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, buttonStyles } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { errorMessage } from "@/lib/api";
import { formatDateTime, fromLocalInput, localTimeZoneLabel } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  AGENT_RUN_STATUSES,
  useAgentRun,
  useAgentRuns,
  useEveryone,
  useTokens,
  type AgentRun,
  type AgentRunStatus,
  type ApiToken,
  type User,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { useCurrentUser } from "../auth";
import { AppLink, navigate, NAVIGATE_EVENT } from "../link";
import { PageHeader } from "../page";
import { CopyButton, copyText } from "../publish/copy-button";
import {
  AGENT_RUN_STATUS_META,
  agentRunAuditHref,
  agentRunFiltersEqual,
  agentRunsHref,
  formatDurationMs,
  hasAgentRunFilters,
  isRangeInvalid,
  isoToLocalInput,
  isUuid,
  MCP_TOOLS,
  MCP_TOOL_SET,
  NO_AGENT_RUN_FILTERS,
  QUICK_RANGES,
  quickRangeSince,
  readAgentRunFiltersFromWindow,
  type AgentRunFilters,
  type QuickRangeId,
} from "../settings/agent-runs-filters";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 50;
const ALL = "all";
const CUSTOM = "__custom__";
const TEXT_DEBOUNCE_MS = 300;

const shortId = (value: string) => value.slice(0, 8);
const shortSession = (value: string) => (value.length > 14 ? `${value.slice(0, 12)}…` : value);

type Translate = ReturnType<typeof useI18n>["t"];
type DebouncedField = "tool" | "token_id" | "mcp_session_id";

interface Lookup {
  people: Map<string, User>;
  tokens: Map<string, ApiToken>;
}

function translatedErrorCode(t: Translate, code: string): string | null {
  const key = `errors.${code}` as MessageKey;
  const text = t(key);
  return text === key ? null : text;
}

/**
 * `/settings/agent-runs`: MCP / agent tool invocation traces (`GET /api/v1/agent-runs`,
 * docs/08 §3.1, docs/09 §2). Visible to all signed-in users: members see their own runs, while
 * administrators see every user's runs with an optional `owner_id` filter and deep links into
 * `/admin/audit`.
 */
export function AgentRunsScreen() {
  const { t } = useI18n();
  const { user } = useCurrentUser();
  const isAdmin = user.role === "admin";
  const results = useRef<HTMLDivElement>(null);

  const [filters, setFiltersState] = useState<AgentRunFilters>(() => readAgentRunFiltersFromWindow(isAdmin));
  const filtersRef = useRef(filters);
  filtersRef.current = filters;

  const [sessionDraft, setSessionDraft] = useState(() => filters.mcp_session_id ?? "");
  const [customToolDraft, setCustomToolDraft] = useState(() => filters.tool ?? "");
  const [customToolMode, setCustomToolMode] = useState(() => Boolean(filters.tool && !MCP_TOOL_SET.has(filters.tool)));
  const [customTokenDraft, setCustomTokenDraft] = useState(() => filters.token_id ?? "");
  const [customTokenMode, setCustomTokenMode] = useState(false);
  const [sinceDraft, setSinceDraft] = useState(() => isoToLocalInput(filters.since));
  const [untilDraft, setUntilDraft] = useState(() => isoToLocalInput(filters.until));
  const [activeQuickRange, setActiveQuickRange] = useState<QuickRangeId | null>(null);
  const timers = useRef<Partial<Record<DebouncedField, ReturnType<typeof setTimeout>>>>({});

  const people = useEveryone(isAdmin);
  const tokens = useTokens(isAdmin);
  const [selected, setSelected] = useState<AgentRun | null>(null);
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);

  const lookup: Lookup = useMemo(
    () => ({
      people: new Map((people.data ?? []).map((p) => [p.id, p])),
      tokens: new Map((tokens.data ?? []).map((tk) => [tk.id, tk])),
    }),
    [people.data, tokens.data],
  );

  const cancelTimer = useCallback((field: DebouncedField) => {
    const timer = timers.current[field];
    if (timer !== undefined) {
      clearTimeout(timer);
      delete timers.current[field];
    }
  }, []);

  const cancelAllTimers = useCallback(() => {
    for (const timer of Object.values(timers.current)) {
      if (timer !== undefined) clearTimeout(timer);
    }
    timers.current = {};
  }, []);

  useEffect(() => cancelAllTimers, [cancelAllTimers]);

  const syncUrl = useCallback(
    (next: AgentRunFilters) => {
      const normalized = isAdmin ? next : { ...next, owner_id: null };
      const href = agentRunsHref(normalized);
      if (typeof window !== "undefined" && href !== window.location.pathname + window.location.search) {
        navigate(href, { replace: true });
      }
    },
    [isAdmin],
  );

  const syncAllDrafts = useCallback((next: AgentRunFilters) => {
    setSessionDraft(next.mcp_session_id ?? "");
    setCustomToolDraft(next.tool ?? "");
    setCustomTokenDraft(next.token_id ?? "");
    setSinceDraft(isoToLocalInput(next.since));
    setUntilDraft(isoToLocalInput(next.until));
  }, []);

  /** Patch a subset of filters without clobbering unrelated in-progress text drafts. */
  const patchFilters = useCallback(
    (
      patch: Partial<AgentRunFilters>,
      { syncTimeDrafts = false, keepQuickRange = true }: { syncTimeDrafts?: boolean; keepQuickRange?: boolean } = {},
    ) => {
      if ("tool" in patch) {
        cancelTimer("tool");
        setCustomToolDraft(patch.tool ?? "");
      }
      if ("token_id" in patch) {
        cancelTimer("token_id");
        setCustomTokenDraft(patch.token_id ?? "");
      }
      if ("mcp_session_id" in patch) {
        cancelTimer("mcp_session_id");
        setSessionDraft(patch.mcp_session_id ?? "");
      }
      if (syncTimeDrafts) {
        if ("since" in patch) setSinceDraft(isoToLocalInput(patch.since ?? null));
        if ("until" in patch) setUntilDraft(isoToLocalInput(patch.until ?? null));
      }
      if (!keepQuickRange) setActiveQuickRange(null);
      const merged: AgentRunFilters = { ...filtersRef.current, ...patch };
      const next = isAdmin ? merged : { ...merged, owner_id: null };
      filtersRef.current = next;
      setFiltersState(next);
      syncUrl(next);
    },
    [cancelTimer, isAdmin, syncUrl],
  );

  /** Replace every filter at once (clear all, drawer quick-filter). */
  const replaceAllFilters = useCallback(
    (next: AgentRunFilters) => {
      cancelAllTimers();
      const normalized = isAdmin ? next : { ...next, owner_id: null };
      filtersRef.current = normalized;
      setFiltersState(normalized);
      syncAllDrafts(normalized);
      setCustomToolMode(Boolean(normalized.tool && !MCP_TOOL_SET.has(normalized.tool)));
      setCustomTokenMode(false);
      setActiveQuickRange(null);
      syncUrl(normalized);
    },
    [cancelAllTimers, isAdmin, syncAllDrafts, syncUrl],
  );

  // Sync from browser Back/Forward or external SPA navigation (e.g. clicking sidebar or Tokens link).
  useEffect(() => {
    function syncFromLocation() {
      if (window.location.pathname !== "/settings/agent-runs") return;
      const fromUrl = readAgentRunFiltersFromWindow(isAdmin);
      if (agentRunFiltersEqual(fromUrl, filtersRef.current)) return;
      cancelAllTimers();
      filtersRef.current = fromUrl;
      setFiltersState(fromUrl);
      syncAllDrafts(fromUrl);
      setCustomToolMode(Boolean(fromUrl.tool && !MCP_TOOL_SET.has(fromUrl.tool)));
      setCustomTokenMode(false);
      setActiveQuickRange(null);
    }
    window.addEventListener("popstate", syncFromLocation);
    window.addEventListener(NAVIGATE_EVENT, syncFromLocation);
    return () => {
      window.removeEventListener("popstate", syncFromLocation);
      window.removeEventListener(NAVIGATE_EVENT, syncFromLocation);
    };
  }, [cancelAllTimers, isAdmin, syncAllDrafts]);

  const showCustomToolInput = customToolMode || Boolean(filters.tool && !MCP_TOOL_SET.has(filters.tool));
  const tokensLoaded = !tokens.isPending;
  const knownToken = Boolean(filters.token_id && lookup.tokens.has(filters.token_id));
  const showCustomTokenInput = customTokenMode || Boolean(filters.token_id && tokensLoaded && !knownToken);

  const toolOptions = useMemo(() => {
    const options = [
      { id: ALL, label: t("agentRuns.filters.anyTool") },
      ...MCP_TOOLS.map((tool) => ({ id: tool, label: tool })),
      { id: CUSTOM, label: t("agentRuns.filters.customTool") },
    ];
    return options;
  }, [t]);

  const toolSelectValue = showCustomToolInput ? CUSTOM : (filters.tool ?? ALL);

  const tokenOptions = useMemo(() => {
    const options = [{ id: ALL, label: t("agentRuns.filters.anyToken") }];
    const scopedTokens =
      isAdmin && filters.owner_id
        ? (tokens.data ?? []).filter((tk) => tk.user_id === filters.owner_id)
        : (tokens.data ?? []);
    for (const token of scopedTokens) {
      const ownerUsername = lookup.people.get(token.user_id)?.username;
      const label =
        isAdmin && !filters.owner_id && token.user_id !== user.id
          ? t("audit.actor.tokenOf", { name: token.name, owner: ownerUsername ?? shortId(token.user_id) })
          : token.name;
      options.push({ id: token.id, label });
    }
    if (filters.token_id && !showCustomTokenInput && !options.some((o) => o.id === filters.token_id)) {
      options.push({
        id: filters.token_id,
        label: lookup.tokens.get(filters.token_id)?.name ?? shortId(filters.token_id),
      });
    }
    options.push({ id: CUSTOM, label: t("agentRuns.filters.customToken") });
    return options;
  }, [isAdmin, filters.owner_id, filters.token_id, tokens.data, lookup, user.id, showCustomTokenInput, t]);

  const tokenSelectValue = showCustomTokenInput ? CUSTOM : (filters.token_id ?? ALL);

  const ownerOptions = useMemo(() => {
    const options = [{ id: ALL, label: t("agentRuns.filters.anyOwner") }];
    for (const person of people.data ?? []) {
      options.push({ id: person.id, label: `${person.display_name || person.username} (@${person.username})` });
    }
    if (filters.owner_id && !options.some((o) => o.id === filters.owner_id)) {
      options.push({ id: filters.owner_id, label: shortId(filters.owner_id) });
    }
    return options;
  }, [people.data, filters.owner_id, t]);

  function scheduleTextCommit(
    field: DebouncedField,
    rawValue: string,
    { requireUuid = false, immediate = false } = {},
  ) {
    cancelTimer(field);

    const trimmed = rawValue.trim() || null;
    if (requireUuid && trimmed !== null && !isUuid(trimmed)) {
      return;
    }

    const run = () => {
      delete timers.current[field];
      if (filtersRef.current[field] === trimmed) return;
      const next: AgentRunFilters = { ...filtersRef.current, [field]: trimmed };
      filtersRef.current = next;
      setFiltersState(next);
      syncUrl(next);
    };

    if (immediate || trimmed === null) run();
    else timers.current[field] = setTimeout(run, TEXT_DEBOUNCE_MS);
  }

  function handleToolChange(value: string) {
    if (value === CUSTOM) {
      setCustomToolMode(true);
      setCustomToolDraft(filtersRef.current.tool ?? "");
      return;
    }
    setCustomToolMode(false);
    patchFilters({ tool: value === ALL ? null : value });
  }

  function handleTokenChange(value: string) {
    if (value === CUSTOM) {
      setCustomTokenMode(true);
      setCustomTokenDraft(filtersRef.current.token_id ?? "");
      return;
    }
    setCustomTokenMode(false);
    patchFilters({ token_id: value === ALL ? null : value });
  }

  function handleOwnerChange(value: string) {
    const nextOwner = value === ALL ? null : value;
    const currentTokenId = filtersRef.current.token_id;
    const currentToken = currentTokenId ? lookup.tokens.get(currentTokenId) : undefined;
    const tokenMismatch = Boolean(nextOwner && currentToken && currentToken.user_id !== nextOwner);
    if (tokenMismatch) setCustomTokenMode(false);
    patchFilters(tokenMismatch ? { owner_id: nextOwner, token_id: null } : { owner_id: nextOwner });
  }

  function handleSinceChange(value: string) {
    setSinceDraft(value);
    const nextSince = fromLocalInput(value);
    if (value && !nextSince) return;
    patchFilters({ since: nextSince }, { keepQuickRange: false });
  }

  function handleUntilChange(value: string) {
    setUntilDraft(value);
    const nextUntil = fromLocalInput(value);
    if (value && !nextUntil) return;
    patchFilters({ until: nextUntil }, { keepQuickRange: false });
  }

  function applyQuickRange(id: QuickRangeId, hours: number) {
    const since = quickRangeSince(hours);
    setActiveQuickRange(id);
    patchFilters({ since, until: null }, { syncTimeDrafts: true, keepQuickRange: true });
  }

  function clearTimeRange() {
    patchFilters({ since: null, until: null }, { syncTimeDrafts: true, keepQuickRange: false });
  }

  function clearAllFilters() {
    replaceAllFilters(NO_AGENT_RUN_FILTERS);
  }

  const trimmedTokenDraft = customTokenDraft.trim();
  const tokenDraftInvalid = showCustomTokenInput && Boolean(trimmedTokenDraft && !isUuid(trimmedTokenDraft));

  const rangeInvalid = isRangeInvalid(filters.since, filters.until);
  const committedTokenInvalid = Boolean(filters.token_id && !isUuid(filters.token_id));
  const committedOwnerInvalid = Boolean(isAdmin && filters.owner_id && !isUuid(filters.owner_id));
  const queryBlocked = rangeInvalid || committedTokenInvalid || committedOwnerInvalid;
  const blockingMessage = rangeInvalid
    ? t("audit.filters.invalidRange")
    : committedTokenInvalid || committedOwnerInvalid
      ? t("audit.filters.invalidUuid")
      : null;

  const activeFilters: AgentRunFilters = isAdmin ? filters : { ...filters, owner_id: null };
  const filterKey = JSON.stringify(activeFilters);
  const [paging, setPaging] = useState({ filterKey, page: 1 });
  const page = paging.filterKey === filterKey ? paging.page : 1;

  const runs = useAgentRuns(
    { ...activeFilters, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE },
    { enabled: !queryBlocked },
  );

  const filtered =
    hasAgentRunFilters(activeFilters) ||
    Boolean(sessionDraft.trim()) ||
    (showCustomToolInput && Boolean(customToolDraft.trim())) ||
    (showCustomTokenInput && Boolean(customTokenDraft.trim())) ||
    Boolean(sinceDraft) ||
    Boolean(untilDraft);
  const hasTimeFilter = Boolean(filters.since || filters.until || sinceDraft || untilDraft);
  const hasSecondaryRow = isAdmin || showCustomToolInput || showCustomTokenInput;

  return (
    <>
      <PageHeader
        title={t("agentRuns.title")}
        subtitle={t(isAdmin ? "agentRuns.subtitleAdmin" : "agentRuns.subtitle")}
        actions={
          <>
            <Button
              variant="secondary"
              size="small"
              leadingIcon={RiRefreshLine}
              disabled={runs.isFetching || queryBlocked}
              onClick={() => void runs.refetch()}
            >
              {t("agentRuns.refresh")}
            </Button>
            <AppLink
              href="/settings/tokens"
              className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.secondary)}
            >
              <RiKey2Line className={buttonStyles.icon.small} aria-hidden />
              <span className={buttonStyles.label.small}>{t("agentRuns.manageTokens")}</span>
            </AppLink>
          </>
        }
      />

      <section
        aria-label={t("agentRuns.filters.sectionAria")}
        className="flex flex-col gap-3 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-secondary-default"
      >
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <SelectField
            size="sm"
            label={t("agentRuns.filters.tool")}
            value={toolSelectValue}
            onChange={handleToolChange}
            options={toolOptions}
          />
          <SelectField
            size="sm"
            label={t("agentRuns.filters.status")}
            value={filters.status ?? ALL}
            onChange={(value) => patchFilters({ status: value === ALL ? null : (value as AgentRunStatus) })}
            options={[
              { id: ALL, label: t("agentRuns.filters.anyStatus") },
              ...AGENT_RUN_STATUSES.map((id) => ({ id, label: t(`agentRuns.status.${id}`) })),
            ]}
          />
          <SelectField
            size="sm"
            label={t("agentRuns.filters.token")}
            value={tokenSelectValue}
            onChange={handleTokenChange}
            options={tokenOptions}
          />
          <Input
            size="small"
            label={t("agentRuns.filters.sessionId")}
            placeholder={t("agentRuns.filters.sessionIdPlaceholder")}
            value={sessionDraft}
            onChange={(value) => {
              setSessionDraft(value);
              scheduleTextCommit("mcp_session_id", value);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") scheduleTextCommit("mcp_session_id", sessionDraft, { immediate: true });
            }}
          />
        </div>

        {hasSecondaryRow && (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {isAdmin && (
              <SelectField
                size="sm"
                label={t("agentRuns.filters.owner")}
                value={filters.owner_id ?? ALL}
                onChange={handleOwnerChange}
                options={ownerOptions}
              />
            )}
            {showCustomToolInput && (
              <div className="flex items-start gap-1.5">
                <Input
                  size="small"
                  className="min-w-0 flex-1"
                  label={t("agentRuns.filters.customToolLabel")}
                  placeholder={t("agentRuns.filters.customToolPlaceholder")}
                  value={customToolDraft}
                  onChange={(value) => {
                    setCustomToolDraft(value);
                    scheduleTextCommit("tool", value);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") scheduleTextCommit("tool", customToolDraft, { immediate: true });
                  }}
                />
                <Button
                  variant="ghost"
                  size="small"
                  iconOnly
                  leadingIcon={RiCloseLine}
                  aria-label={t("agentRuns.filters.clearTool")}
                  className="mt-6 shrink-0"
                  onClick={() => {
                    setCustomToolMode(false);
                    patchFilters({ tool: null });
                  }}
                />
              </div>
            )}
            {showCustomTokenInput && (
              <div className="flex items-start gap-1.5">
                <Input
                  size="small"
                  className="min-w-0 flex-1"
                  label={t("agentRuns.filters.customTokenLabel")}
                  placeholder={t("agentRuns.filters.customTokenPlaceholder")}
                  value={customTokenDraft}
                  isInvalid={tokenDraftInvalid}
                  hint={tokenDraftInvalid ? t("audit.filters.invalidUuid") : undefined}
                  onChange={(value) => {
                    setCustomTokenDraft(value);
                    scheduleTextCommit("token_id", value, { requireUuid: true });
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      scheduleTextCommit("token_id", customTokenDraft, { requireUuid: true, immediate: true });
                    }
                  }}
                />
                <Button
                  variant="ghost"
                  size="small"
                  iconOnly
                  leadingIcon={RiCloseLine}
                  aria-label={t("agentRuns.filters.clearToken")}
                  className="mt-6 shrink-0"
                  onClick={() => {
                    setCustomTokenMode(false);
                    patchFilters({ token_id: null });
                  }}
                />
              </div>
            )}
          </div>
        )}

        <div className="flex flex-col gap-2 border-t border-separator-border pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-caption-1-medium text-text-secondary">{t("audit.filters.quickRange")}</span>
              {QUICK_RANGES.map((preset) => (
                <Button
                  key={preset.id}
                  size="xs"
                  variant={activeQuickRange === preset.id ? "secondary" : "ghost"}
                  aria-pressed={activeQuickRange === preset.id}
                  onClick={() => applyQuickRange(preset.id, preset.hours)}
                >
                  {t(`audit.ranges.${preset.id}`)}
                </Button>
              ))}
              {hasTimeFilter && (
                <Button size="xs" variant="ghost" onClick={clearTimeRange}>
                  {t("audit.filters.clearTime")}
                </Button>
              )}
            </div>
            <span className="text-caption-1-regular text-text-tertiary">
              {t("audit.filters.timezoneNote", { tz: tzLabel })}
            </span>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              size="small"
              type="datetime-local"
              label={t("audit.filters.since")}
              value={sinceDraft}
              isInvalid={rangeInvalid}
              onChange={handleSinceChange}
            />
            <Input
              size="small"
              type="datetime-local"
              label={t("audit.filters.until")}
              value={untilDraft}
              isInvalid={rangeInvalid}
              hint={rangeInvalid ? t("audit.filters.invalidRange") : undefined}
              onChange={handleUntilChange}
            />
          </div>
        </div>

        {filtered && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {filters.tool && (
                <Chip color="soft" className="h-7 gap-1 font-mono">
                  {t("agentRuns.filters.toolChip", { tool: filters.tool })}
                  <button
                    type="button"
                    aria-label={t("agentRuns.filters.clearTool")}
                    className="rounded-sm text-foreground-icon-tertiary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => {
                      setCustomToolMode(false);
                      patchFilters({ tool: null });
                    }}
                  >
                    <RiCloseLine className="size-3.5" aria-hidden />
                  </button>
                </Chip>
              )}
              {filters.mcp_session_id && (
                <Chip color="blue" className="h-7 gap-1 font-mono">
                  {t("agentRuns.filters.sessionChip", { id: shortSession(filters.mcp_session_id) })}
                  <button
                    type="button"
                    aria-label={t("agentRuns.filters.clearSession")}
                    className="rounded-sm text-current/70 outline-none hover:text-current focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => patchFilters({ mcp_session_id: null })}
                  >
                    <RiCloseLine className="size-3.5" aria-hidden />
                  </button>
                </Chip>
              )}
              {filters.token_id && (
                <Chip color="soft" className="h-7 gap-1">
                  {t("agentRuns.filters.tokenChip", {
                    name: lookup.tokens.get(filters.token_id)?.name ?? shortId(filters.token_id),
                  })}
                  <button
                    type="button"
                    aria-label={t("agentRuns.filters.clearToken")}
                    className="rounded-sm text-foreground-icon-tertiary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => {
                      setCustomTokenMode(false);
                      patchFilters({ token_id: null });
                    }}
                  >
                    <RiCloseLine className="size-3.5" aria-hidden />
                  </button>
                </Chip>
              )}
              {isAdmin && filters.owner_id && (
                <Chip color="soft" className="h-7 gap-1">
                  {t("agentRuns.filters.ownerChip", {
                    name: lookup.people.get(filters.owner_id)?.username
                      ? `@${lookup.people.get(filters.owner_id)!.username}`
                      : shortId(filters.owner_id),
                  })}
                  <button
                    type="button"
                    aria-label={t("agentRuns.filters.clearOwner")}
                    className="rounded-sm text-foreground-icon-tertiary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => patchFilters({ owner_id: null })}
                  >
                    <RiCloseLine className="size-3.5" aria-hidden />
                  </button>
                </Chip>
              )}
            </div>
            <Button variant="ghost" size="small" leadingIcon={RiFilterOffLine} onClick={clearAllFilters}>
              {t("materials.clearFilters")}
            </Button>
          </div>
        )}
      </section>

      {blockingMessage && <FormError message={blockingMessage} />}

      {queryBlocked ? null : runs.isPending ? (
        <Skeleton className="h-[420px]" />
      ) : runs.isError ? (
        <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
      ) : runs.data.items.length === 0 ? (
        <EmptyState
          icon={filtered ? RiFilterOffLine : RiRobot2Line}
          title={filtered ? t("agentRuns.noMatch") : t("agentRuns.emptyTitle")}
          body={filtered ? undefined : t("agentRuns.emptyBody")}
          action={
            filtered ? (
              <Button variant="secondary" size="small" onClick={clearAllFilters}>
                {t("materials.clearFilters")}
              </Button>
            ) : (
              <AppLink
                href="/settings/tokens"
                className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.primary)}
              >
                <RiKey2Line className={buttonStyles.icon.small} aria-hidden />
                <span className={buttonStyles.label.small}>{t("agentRuns.emptyAction")}</span>
              </AppLink>
            )
          }
        />
      ) : (
        <div ref={results} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("agentRuns.count", { count: runs.data.total })}
          </span>
          <div
            className={cx(
              "overflow-hidden rounded-2xl bg-background-primary-default shadow-xs dark:bg-background-secondary-default",
              runs.isPlaceholderData && "opacity-60 transition-opacity",
            )}
          >
            <Table
              aria-label={t("agentRuns.title")}
              size="sm"
              onRowAction={(key) => setSelected(runs.data.items.find((item) => item.id === key) ?? null)}
            >
              <TableHeader>
                <TableColumn>{t("agentRuns.columns.time")}</TableColumn>
                <TableColumn isRowHeader>{t("agentRuns.columns.tool")}</TableColumn>
                <TableColumn>{t("agentRuns.columns.status")}</TableColumn>
                <TableColumn>{t("agentRuns.columns.errorCode")}</TableColumn>
                <TableColumn>{t("agentRuns.columns.duration")}</TableColumn>
                <TableColumn>{t("agentRuns.columns.summary")}</TableColumn>
                <TableColumn>{t("agentRuns.columns.session")}</TableColumn>
              </TableHeader>
              <TableBody>
                {runs.data.items.map((run) => (
                  <AgentRunRow key={run.id} run={run} lookup={lookup} isAdmin={isAdmin} />
                ))}
              </TableBody>
            </Table>
          </div>
          {runs.data.total > PAGE_SIZE && (
            <Pagination
              page={page}
              totalPages={Math.ceil(runs.data.total / PAGE_SIZE)}
              onChange={(next) => {
                setPaging({ filterKey, page: next });
                results.current?.scrollIntoView({ block: "start", behavior: "smooth" });
              }}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="justify-center"
            />
          )}
        </div>
      )}

      {selected && (
        <AgentRunDrawer
          selected={selected}
          lookup={lookup}
          isAdmin={isAdmin}
          onClose={() => setSelected(null)}
          onFilterSession={(sessionId) => {
            setSelected(null);
            replaceAllFilters({ ...NO_AGENT_RUN_FILTERS, mcp_session_id: sessionId });
          }}
          onFilterTool={(tool) => {
            setSelected(null);
            replaceAllFilters({ ...NO_AGENT_RUN_FILTERS, tool });
          }}
        />
      )}
    </>
  );
}

function StatusChip({ status }: { status: AgentRunStatus }) {
  const { t } = useI18n();
  const meta = AGENT_RUN_STATUS_META[status];
  const Icon = status === "ok" ? RiCheckboxCircleLine : status === "denied" ? RiForbidLine : RiCloseCircleLine;
  return (
    <Chip variant="caption" color={meta.color} className="gap-1">
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {t(meta.label)}
    </Chip>
  );
}

/**
 * Inline copy trigger for a cell inside a clickable React Aria `TableRow`. Stops pointer/mouse/key
 * propagation so copying never opens the row detail drawer via `onRowAction`.
 */
function InlineCopyButton({ value, ariaLabel }: { value: string; ariaLabel: string }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(timer);
  }, [copied]);

  return (
    <button
      type="button"
      aria-label={ariaLabel}
      className="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-foreground-icon-tertiary outline-none transition-colors hover:bg-background-tertiary-default hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") event.stopPropagation();
      }}
      onClick={(event) => {
        event.stopPropagation();
        void copyText(value).then((ok) => {
          if (ok) setCopied(true);
        });
      }}
    >
      {copied ? <RiCheckLine className="size-3.5 text-status-lime-text" aria-hidden /> : <RiFileCopyLine className="size-3.5" aria-hidden />}
    </button>
  );
}

function AgentRunRow({ run, lookup, isAdmin }: { run: AgentRun; lookup: Lookup; isAdmin: boolean }) {
  const { t, locale } = useI18n();
  const token = run.token_id ? lookup.tokens.get(run.token_id) : undefined;
  const owner = isAdmin && run.owner_id ? lookup.people.get(run.owner_id) : undefined;
  const metaParts: string[] = [];
  if (token?.name) metaParts.push(token.name);
  else if (run.token_id) metaParts.push(shortId(run.token_id));
  if (owner) metaParts.push(`@${owner.username}`);

  return (
    <TableRow id={run.id} className="cursor-pointer hover:bg-background-secondary-hover">
      <TableCell>
        <span className="whitespace-nowrap text-body-2-regular text-text-tertiary">
          {formatDateTime(run.created_at, locale)}
        </span>
      </TableCell>
      <TableCell>
        <span className="flex min-w-0 flex-col gap-0.5">
          <code className="max-w-[220px] truncate font-mono text-body-2-medium text-text-primary" dir="ltr">
            {run.tool}
          </code>
          {metaParts.length > 0 && (
            <span className="max-w-[220px] truncate text-caption-1-regular text-text-tertiary">
              {metaParts.join(" · ")}
            </span>
          )}
        </span>
      </TableCell>
      <TableCell>
        <StatusChip status={run.status} />
      </TableCell>
      <TableCell>
        {run.error_code ? (
          <Chip
            variant="caption"
            color={run.status === "denied" ? "orange" : "rose"}
            className="max-w-[200px] truncate font-mono"
            dir="ltr"
          >
            {run.error_code}
          </Chip>
        ) : (
          <span className="text-caption-1-regular text-text-tertiary">—</span>
        )}
      </TableCell>
      <TableCell>
        <span className="whitespace-nowrap font-mono text-caption-1-regular text-text-secondary" dir="ltr">
          {formatDurationMs(run.duration_ms)}
        </span>
      </TableCell>
      <TableCell>
        {run.result_summary ? (
          <span
            className="block max-w-[260px] truncate text-body-2-regular text-text-secondary"
            title={run.result_summary}
          >
            {run.result_summary}
          </span>
        ) : (
          <span className="text-caption-1-regular text-text-tertiary">—</span>
        )}
      </TableCell>
      <TableCell>
        {run.mcp_session_id ? (
          <span className="inline-flex items-center gap-1">
            <code
              className="rounded-md bg-background-secondary-default px-1.5 py-0.5 font-mono text-caption-1-regular text-text-secondary dark:bg-background-tertiary-default"
              title={run.mcp_session_id}
              dir="ltr"
            >
              {shortSession(run.mcp_session_id)}
            </code>
            <InlineCopyButton value={run.mcp_session_id} ariaLabel={t("agentRuns.row.copySession")} />
          </span>
        ) : (
          <span className="text-caption-1-regular text-text-tertiary">—</span>
        )}
      </TableCell>
    </TableRow>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-caption-1-medium text-text-tertiary">{label}</dt>
      <dd className="min-w-0 text-body-2-regular break-words text-text-primary">{children}</dd>
    </div>
  );
}

function AgentRunDrawer({
  selected,
  lookup,
  isAdmin,
  onClose,
  onFilterSession,
  onFilterTool,
}: {
  selected: AgentRun;
  lookup: Lookup;
  isAdmin: boolean;
  onClose: () => void;
  onFilterSession: (sessionId: string) => void;
  onFilterTool: (tool: string) => void;
}) {
  const { t, locale } = useI18n();
  const detail = useAgentRun(selected.id);
  const run = detail.data ?? selected;

  const token = run.token_id ? lookup.tokens.get(run.token_id) : undefined;
  const owner = isAdmin && run.owner_id ? lookup.people.get(run.owner_id) : undefined;
  const errorExplanation = run.error_code ? translatedErrorCode(t, run.error_code) : null;
  const formattedArguments = useMemo(() => JSON.stringify(run.arguments ?? {}, null, 2), [run.arguments]);

  return (
    <Drawer
      isOpen
      wide
      onClose={onClose}
      title={
        <span className="flex flex-wrap items-center gap-2">
          <code className="font-mono break-all" dir="ltr">
            {run.tool}
          </code>
          <StatusChip status={run.status} />
        </span>
      }
      footer={
        <>
          {run.mcp_session_id && (
            <Button
              variant="secondary"
              size="small"
              leadingIcon={RiFilter3Line}
              onClick={() => onFilterSession(run.mcp_session_id!)}
            >
              {t("agentRuns.drawer.filterSession")}
            </Button>
          )}
          <Button variant="secondary" size="small" onClick={() => onFilterTool(run.tool)}>
            {t("agentRuns.drawer.filterTool")}
          </Button>
          {isAdmin && (
            <AppLink
              href={agentRunAuditHref(run)}
              onClick={onClose}
              className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.secondary)}
            >
              <RiHistoryLine className={buttonStyles.icon.small} aria-hidden />
              <span className={buttonStyles.label.small}>{t("agentRuns.drawer.viewAudit")}</span>
              <RiArrowRightUpLine className={buttonStyles.icon.small} aria-hidden />
            </AppLink>
          )}
        </>
      }
    >
      {detail.isError && <FormError message={errorMessage(detail.error, t)} />}

      <dl className="grid gap-3 sm:grid-cols-2">
        <Fact label={t("agentRuns.drawer.createdAt")}>
          <span>{formatDateTime(run.created_at, locale)}</span>
          <span className="block font-mono text-caption-1-regular text-text-tertiary" dir="ltr">
            {run.created_at}
          </span>
        </Fact>

        <Fact label={t("agentRuns.drawer.status")}>
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusChip status={run.status} />
            {run.error_code && (
              <Chip variant="caption" color={run.status === "denied" ? "orange" : "rose"} className="font-mono" dir="ltr">
                {run.error_code}
              </Chip>
            )}
          </div>
          {errorExplanation && <p className="mt-1 text-caption-1-regular text-text-secondary">{errorExplanation}</p>}
        </Fact>

        <Fact label={t("agentRuns.drawer.duration")}>
          <span className="font-mono" dir="ltr">
            {formatDurationMs(run.duration_ms)}
          </span>
          {run.duration_ms >= 1000 && (
            <span className="ml-1.5 font-mono text-caption-1-regular text-text-tertiary" dir="ltr">
              ({t("agentRuns.drawer.rawMs", { ms: run.duration_ms })})
            </span>
          )}
        </Fact>

        <Fact label={t("agentRuns.drawer.runId")}>
          <code className="font-mono text-caption-1-regular break-all text-text-secondary select-all" dir="ltr">
            {run.id}
          </code>
        </Fact>

        <Fact label={t("agentRuns.drawer.token")}>
          {run.token_id ? (
            <div className="flex flex-col gap-0.5">
              {token && <span className="text-body-2-medium text-text-primary">{token.name}</span>}
              <span className="inline-flex items-center gap-1">
                <code className="font-mono text-caption-1-regular break-all text-text-tertiary select-all" dir="ltr">
                  {run.token_id}
                </code>
                <InlineCopyButton value={run.token_id} ariaLabel={t("agentRuns.drawer.copyTokenId")} />
              </span>
            </div>
          ) : (
            <span className="text-text-tertiary">—</span>
          )}
        </Fact>

        <Fact label={t("agentRuns.drawer.session")}>
          {run.mcp_session_id ? (
            <span className="inline-flex items-center gap-1">
              <code className="font-mono text-caption-1-regular break-all text-text-primary select-all" dir="ltr">
                {run.mcp_session_id}
              </code>
              <InlineCopyButton value={run.mcp_session_id} ariaLabel={t("agentRuns.row.copySession")} />
            </span>
          ) : (
            <span className="text-text-tertiary">—</span>
          )}
        </Fact>

        {isAdmin && (
          <Fact label={t("agentRuns.drawer.owner")}>
            {run.owner_id ? (
              <div className="flex flex-col gap-0.5">
                {owner && (
                  <span>
                    {owner.display_name || owner.username}{" "}
                    <span className="text-text-tertiary">@{owner.username}</span>
                  </span>
                )}
                <code className="font-mono text-caption-1-regular break-all text-text-tertiary select-all" dir="ltr">
                  {run.owner_id}
                </code>
              </div>
            ) : (
              <span className="text-text-tertiary">—</span>
            )}
          </Fact>
        )}
      </dl>

      <section className="flex flex-col gap-2">
        <h3 className="text-body-semibold text-text-primary">{t("agentRuns.drawer.resultSummary")}</h3>
        <div className="rounded-xl bg-background-secondary-default p-3 text-body-2-regular whitespace-pre-wrap break-words text-text-primary dark:bg-background-tertiary-default">
          {run.result_summary ? (
            run.result_summary
          ) : (
            <span className="text-text-tertiary">{t("agentRuns.drawer.noSummary")}</span>
          )}
        </div>
      </section>

      <section className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-col gap-0.5">
            <h3 className="text-body-semibold text-text-primary">{t("agentRuns.drawer.arguments")}</h3>
            <p className="text-caption-1-regular text-text-tertiary">{t("agentRuns.drawer.argumentsSanitizedNote")}</p>
          </div>
          <CopyButton text={formattedArguments} label={t("agentRuns.drawer.copyArguments")} />
        </div>
        <pre
          className="max-h-80 overflow-auto rounded-xl bg-background-secondary-default p-3 font-mono text-caption-1-regular text-text-primary dark:bg-background-tertiary-default"
          dir="ltr"
        >
          {formattedArguments}
        </pre>
      </section>
    </Drawer>
  );
}
