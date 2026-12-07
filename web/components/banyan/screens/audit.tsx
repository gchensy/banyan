"use client";

import { RiArrowRightUpLine, RiCloseLine, RiFilterOffLine, RiHistoryLine } from "@remixicon/react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { formatDateTime, fromLocalInput, localTimeZoneLabel } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  ACTOR_TYPES,
  platformName,
  SCOPES,
  useAuditLogs,
  useEveryone,
  usePlatforms,
  useTokens,
  type ActorType,
  type ApiToken,
  type AuditLog,
  type User,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AdminOnly } from "../admin-only";
import { AppLink, navigate, NAVIGATE_EVENT } from "../link";
import { PageHeader } from "../page";
import {
  auditFiltersEqual,
  auditHref,
  auditJobId,
  hasAuditFilters,
  isRangeInvalid,
  isoToLocalInput,
  isUuid,
  NO_AUDIT_FILTERS,
  QUICK_RANGES,
  quickRangeSince,
  readAuditFiltersFromWindow,
  type AuditFilters,
  type QuickRangeId,
} from "../settings/audit-filters";
import { ACTION_PREFIXES, AUDIT_ACTIONS, TARGET_TYPES, VIA } from "../settings/audit-labels";
import { USER_STATUS } from "../settings/labels";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 50;
const ALL = "all";
const CUSTOM_ACTOR = "__custom__";
const TEXT_DEBOUNCE_MS = 300;

const short = (id: string) => id.slice(0, 8);

/** Recorded without an actor because nobody was signed in yet, though the person is the target. */
const SELF_ACTIONS = new Set(["auth.setup", "auth.signup", "auth.login"]);

type Translate = ReturnType<typeof useI18n>["t"];

/** A message by a key built from data, or `fallback` when there is none (a newer action, say). */
function labelOr(t: Translate, key: string, fallback: string): string {
  const text = t(key as MessageKey);
  return text === key ? fallback : text;
}

interface Lookup {
  people: Map<string, User>;
  tokens: Map<string, ApiToken>;
}

type DebouncedField = "target_id" | "job_id" | "actor_id";

/**
 * `/admin/audit`: the audit trail, newest first (docs/09 §2, docs/11 §3). Supports all backend
 * filters synced with URL query params, quick time ranges with `since <= until` validation, and
 * bidirectional navigation with `/publish/[jobId]`.
 */
export function AuditScreen() {
  return (
    <AdminOnly>
      <Audit />
    </AdminOnly>
  );
}

function Audit() {
  const { t } = useI18n();
  const results = useRef<HTMLDivElement>(null);
  const [filters, setFiltersState] = useState<AuditFilters>(readAuditFiltersFromWindow);
  const filtersRef = useRef(filters);
  filtersRef.current = filters;

  const [targetIdDraft, setTargetIdDraft] = useState(() => filters.target_id ?? "");
  const [jobIdDraft, setJobIdDraft] = useState(() => filters.job_id ?? "");
  const [customActorDraft, setCustomActorDraft] = useState(() => filters.actor_id ?? "");
  const [customActorMode, setCustomActorMode] = useState(false);
  const [sinceDraft, setSinceDraft] = useState(() => isoToLocalInput(filters.since));
  const [untilDraft, setUntilDraft] = useState(() => isoToLocalInput(filters.until));
  const [activeQuickRange, setActiveQuickRange] = useState<QuickRangeId | null>(null);
  const timers = useRef<Partial<Record<DebouncedField, ReturnType<typeof setTimeout>>>>({});

  const people = useEveryone(true);
  const tokens = useTokens(true);
  const [open, setOpen] = useState<AuditLog | null>(null);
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

  const syncUrl = useCallback((next: AuditFilters) => {
    const href = auditHref(next);
    if (typeof window !== "undefined" && href !== window.location.pathname + window.location.search) {
      navigate(href, { replace: true });
    }
  }, []);

  const syncAllDrafts = useCallback((next: AuditFilters) => {
    setTargetIdDraft(next.target_id ?? "");
    setJobIdDraft(next.job_id ?? "");
    setCustomActorDraft(next.actor_id ?? "");
    setSinceDraft(isoToLocalInput(next.since));
    setUntilDraft(isoToLocalInput(next.until));
  }, []);

  /** Patch a subset of filters without touching unrelated in-progress text drafts. */
  const patchFilters = useCallback(
    (
      patch: Partial<AuditFilters>,
      { syncTimeDrafts = false, keepQuickRange = true }: { syncTimeDrafts?: boolean; keepQuickRange?: boolean } = {},
    ) => {
      if ("target_id" in patch) {
        cancelTimer("target_id");
        setTargetIdDraft(patch.target_id ?? "");
      }
      if ("job_id" in patch) {
        cancelTimer("job_id");
        setJobIdDraft(patch.job_id ?? "");
      }
      if ("actor_id" in patch) {
        cancelTimer("actor_id");
        setCustomActorDraft(patch.actor_id ?? "");
      }
      if (syncTimeDrafts) {
        if ("since" in patch) setSinceDraft(isoToLocalInput(patch.since ?? null));
        if ("until" in patch) setUntilDraft(isoToLocalInput(patch.until ?? null));
      }
      if (!keepQuickRange) setActiveQuickRange(null);
      const next: AuditFilters = { ...filtersRef.current, ...patch };
      filtersRef.current = next;
      setFiltersState(next);
      syncUrl(next);
    },
    [cancelTimer, syncUrl],
  );

  /** Replace every filter at once (clear all, drawer quick-filter). */
  const replaceAllFilters = useCallback(
    (next: AuditFilters) => {
      cancelAllTimers();
      filtersRef.current = next;
      setFiltersState(next);
      syncAllDrafts(next);
      setCustomActorMode(false);
      setActiveQuickRange(null);
      syncUrl(next);
    },
    [cancelAllTimers, syncAllDrafts, syncUrl],
  );

  // Sync from browser Back/Forward or external SPA navigation (e.g., clicking "Audit log" in sidebar).
  useEffect(() => {
    function syncFromLocation() {
      if (window.location.pathname !== "/admin/audit") return;
      const fromUrl = readAuditFiltersFromWindow();
      if (auditFiltersEqual(fromUrl, filtersRef.current)) return;
      cancelAllTimers();
      filtersRef.current = fromUrl;
      setFiltersState(fromUrl);
      syncAllDrafts(fromUrl);
      setCustomActorMode(false);
      setActiveQuickRange(null);
    }
    window.addEventListener("popstate", syncFromLocation);
    window.addEventListener(NAVIGATE_EVENT, syncFromLocation);
    return () => {
      window.removeEventListener("popstate", syncFromLocation);
      window.removeEventListener(NAVIGATE_EVENT, syncFromLocation);
    };
  }, [cancelAllTimers, syncAllDrafts]);

  const peopleAndTokensLoaded = !people.isPending && !tokens.isPending;
  const knownActor = Boolean(
    filters.actor_id && (lookup.people.has(filters.actor_id) || lookup.tokens.has(filters.actor_id)),
  );
  // Open the custom actor UUID input when explicitly requested OR when a URL carries an unknown actor_id.
  const showCustomActorInput =
    customActorMode || Boolean(filters.actor_id && peopleAndTokensLoaded && !knownActor);

  const actorOptions = useMemo(() => {
    const options = [{ id: ALL, label: t("audit.filters.anyActor") }];
    if (filters.actor_type !== "agent" && filters.actor_type !== "system") {
      for (const person of people.data ?? []) {
        options.push({ id: person.id, label: `${person.display_name || person.username} (@${person.username})` });
      }
    }
    if (filters.actor_type !== "user" && filters.actor_type !== "system") {
      for (const token of tokens.data ?? []) {
        options.push({
          id: token.id,
          label: t("audit.actor.tokenOf", {
            name: token.name,
            owner: lookup.people.get(token.user_id)?.username ?? short(token.user_id),
          }),
        });
      }
    }
    // Keep a deep-linked actor visible while users/tokens are still loading.
    if (filters.actor_id && !showCustomActorInput && !options.some((o) => o.id === filters.actor_id)) {
      options.push({ id: filters.actor_id, label: short(filters.actor_id) });
    }
    options.push({ id: CUSTOM_ACTOR, label: t("audit.filters.customActor") });
    return options;
  }, [people.data, tokens.data, lookup, filters.actor_type, filters.actor_id, showCustomActorInput, t]);

  const actorSelectValue = showCustomActorInput ? CUSTOM_ACTOR : (filters.actor_id ?? ALL);

  const actionPrefixOptions = useMemo(() => {
    const options = [
      { id: ALL, label: t("audit.filters.anyActionPrefix") },
      ...ACTION_PREFIXES.map((prefix) => {
        const key = prefix.slice(0, -1);
        return { id: prefix, label: `${labelOr(t, `audit.prefixes.${key}`, key)} · ${prefix}` };
      }),
    ];
    if (filters.action_prefix && !options.some((o) => o.id === filters.action_prefix)) {
      options.push({ id: filters.action_prefix, label: filters.action_prefix });
    }
    return options;
  }, [filters.action_prefix, t]);

  const actionOptions = useMemo(() => {
    const matching = filters.action_prefix
      ? AUDIT_ACTIONS.filter((id) => id.startsWith(filters.action_prefix!))
      : AUDIT_ACTIONS;
    const options = [
      { id: ALL, label: t("audit.filters.anyAction") },
      ...matching.map((id) => ({ id, label: `${t(`audit.actions.${id}`)} · ${id}` })),
    ];
    if (filters.action && !options.some((o) => o.id === filters.action)) {
      options.push({ id: filters.action, label: labelOr(t, `audit.actions.${filters.action}`, filters.action) });
    }
    return options;
  }, [filters.action_prefix, filters.action, t]);

  const targetTypeOptions = useMemo(() => {
    const options = [
      { id: ALL, label: t("audit.filters.anyTarget") },
      ...TARGET_TYPES.map((id) => ({ id, label: t(`audit.targets.${id}`) })),
    ];
    if (filters.target_type && !options.some((o) => o.id === filters.target_type)) {
      options.push({ id: filters.target_type, label: filters.target_type });
    }
    return options;
  }, [filters.target_type, t]);

  function scheduleTextCommit(field: DebouncedField, rawValue: string, { requireUuid = false, immediate = false } = {}) {
    cancelTimer(field);

    const trimmed = rawValue.trim() || null;
    if (requireUuid && trimmed !== null && !isUuid(trimmed)) {
      return;
    }

    const run = () => {
      delete timers.current[field];
      if (filtersRef.current[field] === trimmed) return;
      const next: AuditFilters = { ...filtersRef.current, [field]: trimmed };
      filtersRef.current = next;
      setFiltersState(next);
      syncUrl(next);
    };

    if (immediate || trimmed === null) run();
    else timers.current[field] = setTimeout(run, TEXT_DEBOUNCE_MS);
  }

  function handleActorTypeChange(value: string) {
    const nextType: ActorType | null = value === ALL ? null : (value as ActorType);
    let nextActorId = filtersRef.current.actor_id;
    let nextCustomMode = customActorMode;
    let actorChanged = false;
    if (nextType === "system") {
      nextActorId = null;
      nextCustomMode = false;
      actorChanged = true;
    } else if (nextType === "user" && nextActorId && lookup.tokens.has(nextActorId) && !lookup.people.has(nextActorId)) {
      nextActorId = null;
      nextCustomMode = false;
      actorChanged = true;
    } else if (nextType === "agent" && nextActorId && lookup.people.has(nextActorId) && !lookup.tokens.has(nextActorId)) {
      nextActorId = null;
      nextCustomMode = false;
      actorChanged = true;
    }
    setCustomActorMode(nextCustomMode);
    patchFilters(actorChanged ? { actor_type: nextType, actor_id: nextActorId } : { actor_type: nextType });
  }

  function handleActorChange(value: string) {
    if (value === CUSTOM_ACTOR) {
      setCustomActorMode(true);
      setCustomActorDraft(filtersRef.current.actor_id ?? "");
      return;
    }
    setCustomActorMode(false);
    patchFilters({ actor_id: value === ALL ? null : value });
  }

  function handleActionPrefixChange(value: string) {
    const nextPrefix = value === ALL ? null : value;
    const currentAction = filtersRef.current.action;
    const keepAction = currentAction && (!nextPrefix || currentAction.startsWith(nextPrefix));
    patchFilters({ action_prefix: nextPrefix, action: keepAction ? currentAction : null });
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
    replaceAllFilters(NO_AUDIT_FILTERS);
  }

  const trimmedJobDraft = jobIdDraft.trim();
  const trimmedActorDraft = customActorDraft.trim();
  const jobDraftInvalid = Boolean(trimmedJobDraft && !isUuid(trimmedJobDraft));
  const actorDraftInvalid = showCustomActorInput && Boolean(trimmedActorDraft && !isUuid(trimmedActorDraft));

  const rangeInvalid = isRangeInvalid(filters.since, filters.until);
  const committedJobInvalid = Boolean(filters.job_id && !isUuid(filters.job_id));
  const committedActorInvalid = Boolean(filters.actor_id && !isUuid(filters.actor_id));
  const queryBlocked = rangeInvalid || committedJobInvalid || committedActorInvalid;
  const blockingMessage = rangeInvalid
    ? t("audit.filters.invalidRange")
    : committedJobInvalid || committedActorInvalid
      ? t("audit.filters.invalidUuid")
      : null;

  const filterKey = JSON.stringify(filters);
  const [paging, setPaging] = useState({ filterKey, page: 1 });
  const page = paging.filterKey === filterKey ? paging.page : 1;
  const logs = useAuditLogs(
    { ...filters, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE },
    { enabled: !queryBlocked },
  );

  const filtered =
    hasAuditFilters(filters) ||
    Boolean(targetIdDraft.trim()) ||
    Boolean(jobIdDraft.trim()) ||
    (showCustomActorInput && Boolean(customActorDraft.trim())) ||
    Boolean(sinceDraft) ||
    Boolean(untilDraft);
  const hasTimeFilter = Boolean(filters.since || filters.until || sinceDraft || untilDraft);

  return (
    <>
      <PageHeader title={t("audit.title")} subtitle={t("audit.subtitle")} />

      <section
        aria-label={t("audit.filters.sectionAria")}
        className="flex flex-col gap-3 rounded-2xl bg-background-primary-default p-4 shadow-xs dark:bg-background-secondary-default"
      >
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <SelectField
            size="sm"
            label={t("audit.filters.actorType")}
            value={filters.actor_type ?? ALL}
            onChange={handleActorTypeChange}
            options={[
              { id: ALL, label: t("audit.filters.anyActorType") },
              ...ACTOR_TYPES.map((id) => ({ id, label: t(`audit.actorTypes.${id}`) })),
            ]}
          />
          <SelectField
            size="sm"
            label={t("audit.filters.actor")}
            value={actorSelectValue}
            onChange={handleActorChange}
            options={actorOptions}
            isDisabled={filters.actor_type === "system" && !filters.actor_id}
          />
          <SelectField
            size="sm"
            label={t("audit.filters.actionPrefix")}
            value={filters.action_prefix ?? ALL}
            onChange={handleActionPrefixChange}
            options={actionPrefixOptions}
          />
          <SelectField
            size="sm"
            label={t("audit.filters.action")}
            value={filters.action ?? ALL}
            onChange={(value) => patchFilters({ action: value === ALL ? null : value })}
            options={actionOptions}
          />
        </div>

        <div className={cx("grid gap-3 sm:grid-cols-2", showCustomActorInput ? "xl:grid-cols-4" : "xl:grid-cols-3")}>
          <SelectField
            size="sm"
            label={t("audit.filters.target")}
            value={filters.target_type ?? ALL}
            onChange={(value) => patchFilters({ target_type: value === ALL ? null : value })}
            options={targetTypeOptions}
          />
          <Input
            size="small"
            label={t("audit.filters.targetIdLabel")}
            placeholder={t("audit.filters.targetIdPlaceholder")}
            value={targetIdDraft}
            onChange={(value) => {
              setTargetIdDraft(value);
              scheduleTextCommit("target_id", value);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") scheduleTextCommit("target_id", targetIdDraft, { immediate: true });
            }}
          />
          <Input
            size="small"
            label={t("audit.filters.jobIdLabel")}
            placeholder={t("audit.filters.jobIdPlaceholder")}
            value={jobIdDraft}
            isInvalid={jobDraftInvalid}
            hint={jobDraftInvalid ? t("audit.filters.invalidUuid") : undefined}
            onChange={(value) => {
              setJobIdDraft(value);
              scheduleTextCommit("job_id", value, { requireUuid: true });
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") scheduleTextCommit("job_id", jobIdDraft, { requireUuid: true, immediate: true });
            }}
          />
          {showCustomActorInput && (
            <div className="flex items-start gap-1.5">
              <Input
                size="small"
                className="min-w-0 flex-1"
                label={t("audit.filters.customActorLabel")}
                placeholder={t("audit.filters.customActorPlaceholder")}
                value={customActorDraft}
                isInvalid={actorDraftInvalid}
                hint={actorDraftInvalid ? t("audit.filters.invalidUuid") : undefined}
                onChange={(value) => {
                  setCustomActorDraft(value);
                  scheduleTextCommit("actor_id", value, { requireUuid: true });
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    scheduleTextCommit("actor_id", customActorDraft, { requireUuid: true, immediate: true });
                  }
                }}
              />
              <Button
                variant="ghost"
                size="small"
                iconOnly
                leadingIcon={RiCloseLine}
                aria-label={t("audit.filters.clearActor")}
                className="mt-6 shrink-0"
                onClick={() => {
                  setCustomActorMode(false);
                  patchFilters({ actor_id: null });
                }}
              />
            </div>
          )}
        </div>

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
              {filters.job_id && isUuid(filters.job_id) && (
                <Chip color="blue" className="h-7 gap-1.5">
                  <AppLink
                    href={`/publish/${encodeURIComponent(filters.job_id)}`}
                    className="inline-flex items-center gap-1 rounded-sm outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                  >
                    {t("audit.filters.jobLinkChip", { id: short(filters.job_id) })}
                    <RiArrowRightUpLine className="size-3.5" aria-hidden />
                  </AppLink>
                  <button
                    type="button"
                    aria-label={t("audit.filters.clearJobId")}
                    className="rounded-sm text-current/70 outline-none hover:text-current focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => patchFilters({ job_id: null })}
                  >
                    <RiCloseLine className="size-3.5" aria-hidden />
                  </button>
                </Chip>
              )}
              {filters.target_id && (
                <Chip color="soft" className="h-7 gap-1">
                  {t("audit.filters.targetId", { id: short(filters.target_id) })}
                  <button
                    type="button"
                    aria-label={t("audit.filters.clearTargetId")}
                    className="rounded-sm text-foreground-icon-tertiary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => patchFilters({ target_id: null })}
                  >
                    <RiCloseLine className="size-3.5" aria-hidden />
                  </button>
                </Chip>
              )}
              {filters.actor_id && (
                <Chip color="soft" className="h-7 gap-1">
                  {t("audit.filters.actorChip", {
                    name:
                      lookup.people.get(filters.actor_id)?.username
                        ? `@${lookup.people.get(filters.actor_id)!.username}`
                        : (lookup.tokens.get(filters.actor_id)?.name ?? short(filters.actor_id)),
                  })}
                  <button
                    type="button"
                    aria-label={t("audit.filters.clearActor")}
                    className="rounded-sm text-foreground-icon-tertiary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    onClick={() => {
                      setCustomActorMode(false);
                      patchFilters({ actor_id: null });
                    }}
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

      {queryBlocked ? null : logs.isPending ? (
        <Skeleton className="h-[420px]" />
      ) : logs.isError ? (
        <ErrorState error={logs.error} onRetry={() => void logs.refetch()} />
      ) : logs.data.items.length === 0 ? (
        <EmptyState
          icon={filtered ? RiFilterOffLine : RiHistoryLine}
          title={filtered ? t("audit.noMatch") : t("audit.empty")}
          action={
            filtered ? (
              <Button variant="secondary" size="small" onClick={clearAllFilters}>
                {t("materials.clearFilters")}
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div ref={results} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("audit.count", { count: logs.data.total })}
          </span>
          <div
            className={cx(
              "overflow-hidden rounded-2xl bg-background-primary-default shadow-xs dark:bg-background-secondary-default",
              logs.isPlaceholderData && "opacity-60 transition-opacity",
            )}
          >
            <Table
              aria-label={t("audit.title")}
              size="sm"
              onRowAction={(key) => setOpen(logs.data.items.find((entry) => entry.id === key) ?? null)}
            >
              <TableHeader>
                <TableColumn>{t("audit.columns.time")}</TableColumn>
                <TableColumn>{t("audit.columns.actor")}</TableColumn>
                <TableColumn isRowHeader>{t("audit.columns.action")}</TableColumn>
                <TableColumn>{t("audit.columns.target")}</TableColumn>
                <TableColumn>{t("audit.columns.details")}</TableColumn>
              </TableHeader>
              <TableBody>
                {logs.data.items.map((entry) => (
                  <AuditRow key={entry.id} entry={entry} lookup={lookup} />
                ))}
              </TableBody>
            </Table>
          </div>
          {logs.data.total > PAGE_SIZE && (
            <Pagination
              page={page}
              totalPages={Math.ceil(logs.data.total / PAGE_SIZE)}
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

      <AuditDrawer
        entry={open}
        lookup={lookup}
        onClose={() => setOpen(null)}
        onFilterTarget={(entry) => {
          setOpen(null);
          replaceAllFilters({ ...NO_AUDIT_FILTERS, target_type: entry.target_type, target_id: entry.target_id });
        }}
        onFilterActor={(entry) => {
          setOpen(null);
          replaceAllFilters({ ...NO_AUDIT_FILTERS, actor_id: entry.actor_id });
        }}
        onFilterJob={(jobId) => {
          setOpen(null);
          replaceAllFilters({ ...NO_AUDIT_FILTERS, job_id: jobId });
        }}
      />
    </>
  );
}

interface Described {
  name: string;
  sub?: string;
}

function useDescribe(lookup: Lookup) {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const platform = (code: unknown) =>
    typeof code === "string" ? platformName(platforms.data?.find((p) => p.code === code), code, locale) : String(code);

  function actor(entry: AuditLog): Described {
    const meta = entry.meta;
    if (entry.actor_type === "user" && entry.actor_id) {
      const person = lookup.people.get(entry.actor_id);
      return person
        ? { name: person.display_name || person.username, sub: `@${person.username}` }
        : { name: short(entry.actor_id) };
    }
    if (entry.actor_type === "agent" && entry.actor_id) {
      const token = lookup.tokens.get(entry.actor_id);
      const ownerId = typeof meta.user_id === "string" ? meta.user_id : token?.user_id;
      const owner = ownerId ? lookup.people.get(ownerId) : undefined;
      return {
        name: t("audit.actor.token", { name: token?.name ?? short(entry.actor_id) }),
        sub: owner ? `@${owner.username}` : undefined,
      };
    }
    // No actor: nobody was signed in yet (setup, sign-up, sign-in), the CLI, or the worker. A
    // successful one is that person acting; a failed sign-in could be anyone.
    if (SELF_ACTIONS.has(entry.action) && entry.target_type === "user" && entry.target_id) {
      const person = lookup.people.get(entry.target_id);
      if (person) return { name: person.display_name || person.username, sub: `@${person.username}` };
    }
    if (entry.action.startsWith("auth.")) return { name: t("audit.actor.visitor") };
    if (meta.via === "cli") return { name: t("audit.actor.cli") };
    return { name: t("audit.actor.system") };
  }

  function target(entry: AuditLog): Described & { href?: string } {
    const type = entry.target_type;
    const id = entry.target_id;
    const meta = entry.meta;
    const typeLabel = type ? labelOr(t, `audit.targets.${type}`, type) : "";
    if (type === "wordlist" && typeof meta.list === "string") {
      return { name: typeLabel, sub: labelOr(t, `wordlist.lists.${meta.list}.title`, meta.list) };
    }
    if (!type || !id) return { name: typeLabel || "—" };
    if (type === "user") {
      const person = lookup.people.get(id);
      return { name: typeLabel, sub: person ? `@${person.username}` : short(id) };
    }
    if (type === "api_token") return { name: typeLabel, sub: lookup.tokens.get(id)?.name ?? short(id) };
    if (type === "account") return { name: typeLabel, sub: short(id), href: `/accounts/${encodeURIComponent(id)}` };
    if (type === "metric_import") {
      const fileName = typeof meta.file_name === "string" && meta.file_name ? meta.file_name : short(id);
      return { name: typeLabel, sub: fileName, href: "/analytics/imports" };
    }
    if (type === "content") return { name: typeLabel, sub: short(id), href: `/contents/${id}` };
    if (type === "publish_job") return { name: typeLabel, sub: short(id), href: `/publish/${id}` };
    if (type === "report") {
      const periodStart = typeof meta.period_start === "string" && meta.period_start ? meta.period_start : short(id);
      return { name: typeLabel, sub: periodStart, href: `/reports/${encodeURIComponent(id)}` };
    }
    if (type === "content_variant") {
      const content = typeof meta.content_id === "string" ? meta.content_id : null;
      const code = typeof meta.platform === "string" ? meta.platform : null;
      return {
        name: typeLabel,
        sub: code ? platform(code) : short(id),
        href: content ? `/contents/${content}${code ? `?platform=${encodeURIComponent(code)}` : ""}` : undefined,
      };
    }
    return { name: typeLabel, sub: short(id) };
  }

  /** The few things worth reading in the list; the drawer shows all of `meta`. */
  function details(entry: AuditLog): string[] {
    const meta = entry.meta;
    const out: string[] = [];
    if (meta.role === "admin" || meta.role === "member") {
      out.push(t("audit.meta.role", { role: t(meta.role === "admin" ? "auth.roleAdmin" : "auth.roleMember") }));
    }
    if (entry.target_type === "user" && (meta.status === "pending" || meta.status === "active" || meta.status === "disabled")) {
      out.push(t("audit.meta.status", { status: t(USER_STATUS[meta.status].label) }));
    }
    if (
      entry.target_type === "account" &&
      (meta.status === "active" || meta.status === "expiring" || meta.status === "expired" || meta.status === "disabled")
    ) {
      out.push(t("audit.meta.status", { status: t(`accounts.status.${meta.status}`) }));
    }
    if (
      typeof meta.health_status === "string" &&
      (meta.health_status === "ok" ||
        meta.health_status === "degraded" ||
        meta.health_status === "down" ||
        meta.health_status === "unknown")
    ) {
      out.push(t("audit.meta.health", { status: t(`channels.health.${meta.health_status}`) }));
    }
    if (typeof meta.total_rows === "number") {
      out.push(t("audit.meta.rotatedRows", { count: meta.total_rows }));
    }
    if (Array.isArray(meta.scopes)) {
      const order = (scope: unknown) => (SCOPES as readonly unknown[]).indexOf(scope);
      const names = [...meta.scopes]
        .sort((a, b) => order(a) - order(b))
        .map((scope) => labelOr(t, `tokens.scope.${String(scope)}`, String(scope)));
      out.push(t("audit.meta.scopes", { scopes: names.join(t("common.listSeparator")) }));
    }
    if (typeof meta.allow_agent_submit === "boolean") {
      out.push(t(meta.allow_agent_submit ? "audit.meta.agentSubmitOn" : "audit.meta.agentSubmitOff"));
    }
    if (typeof meta.count === "number") out.push(t("audit.meta.terms", { count: meta.count }));
    if (typeof meta.platform === "string" && entry.target_type !== "content_variant") out.push(platform(meta.platform));
    if (Array.isArray(meta.platforms)) out.push(meta.platforms.map(platform).join(t("common.listSeparator")));
    if (meta.agent_direct === true) out.push(t("audit.meta.agentDirect"));
    if (meta.agent_modified === true) out.push(t("audit.meta.agentModified"));
    if (meta.outcome === "success" || meta.outcome === "failed") out.push(t(`audit.meta.outcome.${meta.outcome}`));
    if (typeof meta.error_code === "string" && meta.error_code) {
      out.push(t("audit.meta.errorCode", { code: meta.error_code }));
    }
    if (Array.isArray(meta.unfilled) && meta.unfilled.length > 0) {
      const names = meta.unfilled.map((field) =>
        labelOr(t, `publish.extensionFilled.field.${String(field)}`, String(field)),
      );
      out.push(t("audit.meta.unfilled", { fields: names.join(t("common.listSeparator")) }));
    }
    if (typeof meta.kind === "string") {
      const prefix =
        entry.target_type === "channel"
          ? "channels.kind"
          : entry.target_type === "account"
            ? "accounts.credentials.kind"
            : entry.target_type === "metric_import"
              ? "imports.kind"
              : "materials.kind";
      out.push(labelOr(t, `${prefix}.${meta.kind}`, meta.kind));
    }
    if (typeof meta.captured_on === "string" && meta.captured_on) {
      out.push(t("audit.meta.capturedOn", { date: meta.captured_on }));
    }
    if (
      typeof meta.source === "string" &&
      (meta.source === "api" || meta.source === "mcp" || meta.source === "import" || meta.source === "manual")
    ) {
      out.push(t("audit.meta.source", { source: t(`metrics.source.${meta.source}`) }));
    }
    if (typeof meta.rows_created === "number") out.push(t("audit.meta.rowsCreated", { count: meta.rows_created }));
    if (typeof meta.rows_updated === "number" && meta.rows_updated > 0) {
      out.push(t("audit.meta.rowsUpdated", { count: meta.rows_updated }));
    }
    if (typeof meta.rows_deleted === "number") out.push(t("audit.meta.rowsDeleted", { count: meta.rows_deleted }));
    if (typeof meta.topic === "string" && meta.topic) {
      out.push(t("audit.meta.topic", { topic: meta.topic }));
    }
    if (typeof meta.er_lift === "number") {
      out.push(t("audit.meta.erLift", { ratio: meta.er_lift.toFixed(2) }));
    }
    if (typeof meta.period_start === "string" && typeof meta.period_end === "string") {
      out.push(t("audit.meta.reportPeriod", { start: meta.period_start, end: meta.period_end }));
    }
    if (typeof meta.published_count === "number") {
      out.push(t("audit.meta.publishedCount", { count: meta.published_count }));
    }
    if (meta.trigger === "manual" || meta.trigger === "scheduled") {
      out.push(t(`audit.meta.trigger.${meta.trigger}`));
    }
    if (Array.isArray(meta.fields)) {
      const names = meta.fields.map((field) => labelOr(t, `fields.${String(field)}`, String(field)));
      out.push(t("audit.meta.fields", { fields: names.join(t("common.listSeparator")) }));
    }
    return out;
  }

  return { actor, target, details };
}

/**
 * Clickable `AppLink` inside a clickable React Aria `TableRow`: stops pointer/mouse/key/click
 * propagation so clicking or activating the link jumps straight to the publish job without opening
 * the audit drawer via `onRowAction`.
 */
function RowJobLink({ jobId, children }: { jobId: string; children: ReactNode }) {
  return (
    <AppLink
      href={`/publish/${encodeURIComponent(jobId)}`}
      className="inline-flex w-fit items-center gap-0.5 rounded-sm text-caption-1-medium text-status-blue-text underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") event.stopPropagation();
      }}
      onClick={(event) => event.stopPropagation()}
    >
      {children}
      <RiArrowRightUpLine className="size-3.5 shrink-0" aria-hidden />
    </AppLink>
  );
}

function AuditRow({ entry, lookup }: { entry: AuditLog; lookup: Lookup }) {
  const { t, locale } = useI18n();
  const describe = useDescribe(lookup);
  const actor = describe.actor(entry);
  const target = describe.target(entry);
  const details = describe.details(entry);
  const jobId = auditJobId(entry);
  const via = typeof entry.meta.via === "string" ? VIA[entry.meta.via] : undefined;
  const isErrorAction =
    entry.action === "auth.login_failed" ||
    entry.action === "publish.failed" ||
    entry.action === "metrics.account_collect_failed";
  return (
    <TableRow id={entry.id} className="cursor-pointer hover:bg-background-secondary-hover">
      <TableCell>
        <span className="whitespace-nowrap text-body-2-regular text-text-tertiary">{formatDateTime(entry.created_at, locale)}</span>
      </TableCell>
      <TableCell>
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className="max-w-[200px] truncate text-body-2-medium text-text-primary">{actor.name}</span>
          {(actor.sub || via) && (
            <span className="flex items-center gap-1.5 text-caption-1-regular text-text-tertiary">
              {actor.sub && <span className="max-w-[140px] truncate">{actor.sub}</span>}
              {via && (
                <Chip variant="caption" color={entry.actor_type === "agent" ? "purple" : "soft"} className="py-0">
                  {t(via)}
                </Chip>
              )}
            </span>
          )}
        </span>
      </TableCell>
      <TableCell>
        <span className="flex flex-col gap-0.5">
          <span className={cx("text-body-2-medium", isErrorAction ? "text-text-error-primary" : "text-text-primary")}>
            {labelOr(t, `audit.actions.${entry.action}`, entry.action)}
          </span>
          <span className="font-mono text-caption-1-regular text-text-tertiary">{entry.action}</span>
        </span>
      </TableCell>
      <TableCell>
        <span className="flex flex-col gap-0.5">
          <span className="text-body-2-regular text-text-secondary">{target.name}</span>
          {entry.target_type === "publish_job" && jobId ? (
            <RowJobLink jobId={jobId}>{short(jobId)}</RowJobLink>
          ) : (
            <>
              {target.sub && (
                <span className="max-w-[180px] truncate text-caption-1-regular text-text-tertiary">{target.sub}</span>
              )}
              {jobId && <RowJobLink jobId={jobId}>{t("audit.row.jobLink", { id: short(jobId) })}</RowJobLink>}
            </>
          )}
        </span>
      </TableCell>
      <TableCell>
        <span className="flex max-w-[280px] flex-wrap gap-1">
          {details.map((text) => (
            <Chip key={text} variant="caption" color="soft">
              {text}
            </Chip>
          ))}
        </span>
      </TableCell>
    </TableRow>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-caption-1-medium text-text-tertiary">{label}</dt>
      <dd className="min-w-0 text-body-2-regular break-words text-text-primary">{children}</dd>
    </div>
  );
}

function AuditDrawer({
  entry,
  lookup,
  onClose,
  onFilterTarget,
  onFilterActor,
  onFilterJob,
}: {
  entry: AuditLog | null;
  lookup: Lookup;
  onClose: () => void;
  onFilterTarget: (entry: AuditLog) => void;
  onFilterActor: (entry: AuditLog) => void;
  onFilterJob: (jobId: string) => void;
}) {
  const { t, locale } = useI18n();
  const describe = useDescribe(lookup);
  if (!entry) return null;
  const actor = describe.actor(entry);
  const target = describe.target(entry);
  const jobId = auditJobId(entry);
  const via = typeof entry.meta.via === "string" ? VIA[entry.meta.via] : undefined;
  const meta = Object.entries(entry.meta);
  return (
    <Drawer
      isOpen
      onClose={onClose}
      title={labelOr(t, `audit.actions.${entry.action}`, entry.action)}
      footer={
        <>
          {entry.actor_id && (
            <Button variant="secondary" size="small" onClick={() => onFilterActor(entry)}>
              {t("audit.drawer.sameActor")}
            </Button>
          )}
          {entry.target_type && entry.target_id && (
            <Button variant="secondary" size="small" onClick={() => onFilterTarget(entry)}>
              {t("audit.drawer.sameTarget")}
            </Button>
          )}
          {jobId && (
            <Button variant="secondary" size="small" onClick={() => onFilterJob(jobId)}>
              {t("audit.drawer.sameJob")}
            </Button>
          )}
        </>
      }
    >
      <dl className="flex flex-col gap-3">
        <Fact label={t("audit.columns.time")}>{formatDateTime(entry.created_at, locale)}</Fact>
        <Fact label={t("audit.columns.action")}>
          <span className="font-mono">{entry.action}</span>
        </Fact>
        <Fact label={t("audit.columns.actor")}>
          {actor.name}
          {actor.sub && <span className="text-text-tertiary"> {actor.sub}</span>}
          {via && <span className="text-text-tertiary"> · {t(via)}</span>}
        </Fact>
        <Fact label={t("audit.columns.target")}>
          {target.href ? (
            <AppLink
              href={target.href}
              className="rounded-sm text-status-blue-text underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              onClick={onClose}
            >
              {target.name}
              {target.sub ? ` · ${target.sub}` : ""}
            </AppLink>
          ) : (
            <>
              {target.name}
              {target.sub && <span className="text-text-tertiary"> · {target.sub}</span>}
            </>
          )}
          {entry.target_id && <span className="block font-mono text-caption-1-regular text-text-tertiary">{entry.target_id}</span>}
        </Fact>
        {jobId && entry.target_type !== "publish_job" && (
          <Fact label={t("audit.drawer.job")}>
            <AppLink
              href={`/publish/${encodeURIComponent(jobId)}`}
              className="inline-flex items-center gap-1 rounded-sm font-mono text-status-blue-text underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              onClick={onClose}
            >
              {jobId}
              <RiArrowRightUpLine className="size-3.5 shrink-0" aria-hidden />
            </AppLink>
          </Fact>
        )}
        {entry.ip && (
          <Fact label={t("audit.drawer.ip")}>
            <span className="font-mono">{entry.ip}</span>
          </Fact>
        )}
      </dl>
      {meta.length > 0 && (
        <section className="flex flex-col gap-2">
          <h3 className="text-body-semibold text-text-primary">{t("audit.drawer.meta")}</h3>
          <dl className="flex flex-col gap-2 rounded-xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default">
            {meta.map(([key, value]) => (
              <div key={key} className="grid grid-cols-[minmax(0,140px)_minmax(0,1fr)] gap-3">
                <dt className="truncate font-mono text-caption-1-regular text-text-secondary">{key}</dt>
                <dd className="font-mono text-caption-1-regular break-all text-text-primary">
                  {key === "job_id" && typeof value === "string" && value.trim() ? (
                    <AppLink
                      href={`/publish/${encodeURIComponent(value.trim())}`}
                      className="rounded-sm text-status-blue-text underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                      onClick={onClose}
                    >
                      {value}
                    </AppLink>
                  ) : typeof value === "string" ? (
                    value
                  ) : (
                    JSON.stringify(value)
                  )}
                </dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </Drawer>
  );
}
