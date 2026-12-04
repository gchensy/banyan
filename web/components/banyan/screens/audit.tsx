"use client";

import { RiCloseLine, RiFilterOffLine, RiHistoryLine } from "@remixicon/react";
import { useMemo, useRef, useState, type ReactNode } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Pagination } from "@/components/base/pagination/pagination";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { searchParams } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  SCOPES,
  useAuditLogs,
  useEveryone,
  usePlatforms,
  useTokens,
  type ApiToken,
  type AuditFilter,
  type AuditLog,
  type User,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AdminOnly } from "../admin-only";
import { AppLink, navigate } from "../link";
import { PageHeader } from "../page";
import { AUDIT_ACTIONS, TARGET_TYPES, VIA } from "../settings/audit-labels";
import { USER_STATUS } from "../settings/labels";
import { Drawer } from "../ui/drawer";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 50;
const ALL = "all";

type Filters = Pick<AuditFilter, "actor_id" | "action" | "target_type" | "target_id">;
const NO_FILTERS: Filters = { actor_id: null, action: null, target_type: null, target_id: null };

/** The filters the API takes (docs/09 §2), from the query string so other screens can link here. */
function readFilters(): Filters {
  const query = new URLSearchParams(window.location.search);
  return {
    actor_id: query.get("actor_id") || null,
    action: query.get("action") || null,
    target_type: query.get("target_type") || null,
    target_id: query.get("target_id") || null,
  };
}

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

/**
 * `/admin/audit`: the audit trail, newest first (docs/09 §2, docs/11 §3). Each row says who acted (a
 * person, a token and its owner, or the system), how they came in, what they did and to what.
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
  const [filters, setFiltersState] = useState<Filters>(readFilters);
  const filterKey = JSON.stringify(filters);
  const [paging, setPaging] = useState({ filterKey, page: 1 });
  const page = paging.filterKey === filterKey ? paging.page : 1;
  const logs = useAuditLogs({ ...filters, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE });
  const people = useEveryone(true);
  const tokens = useTokens(true);
  const [open, setOpen] = useState<AuditLog | null>(null);

  const lookup: Lookup = useMemo(
    () => ({
      people: new Map((people.data ?? []).map((p) => [p.id, p])),
      tokens: new Map((tokens.data ?? []).map((tk) => [tk.id, tk])),
    }),
    [people.data, tokens.data],
  );

  function setFilters(next: Filters) {
    setFiltersState(next);
    // Replace, not push: changing a filter is not a step worth going back through.
    navigate(`/admin/audit${searchParams({ ...next })}`, { replace: true });
  }
  const set = (name: keyof Filters) => (value: string) => setFilters({ ...filters, [name]: value === ALL ? null : value });
  const filtered = Object.values(filters).some(Boolean);

  const actorOptions = useMemo(() => {
    const options = [
      { id: ALL, label: t("audit.filters.anyActor") },
      ...(people.data ?? []).map((p) => ({ id: p.id, label: `${p.display_name || p.username} (@${p.username})` })),
      ...(tokens.data ?? []).map((tk) => ({
        id: tk.id,
        label: t("audit.actor.tokenOf", { name: tk.name, owner: lookup.people.get(tk.user_id)?.username ?? short(tk.user_id) }),
      })),
    ];
    // A link may name someone the lists above do not have (yet); keep the choice visible.
    if (filters.actor_id && !options.some((o) => o.id === filters.actor_id)) {
      options.push({ id: filters.actor_id, label: short(filters.actor_id) });
    }
    return options;
  }, [people.data, tokens.data, lookup, filters.actor_id, t]);

  return (
    <>
      <PageHeader title={t("audit.title")} subtitle={t("audit.subtitle")} />
      <div className="flex flex-wrap items-end gap-2 px-1">
        <SelectField
          size="sm"
          className="w-56"
          label={t("audit.filters.actor")}
          value={filters.actor_id ?? ALL}
          onChange={set("actor_id")}
          options={actorOptions}
        />
        <SelectField
          size="sm"
          className="w-56"
          label={t("audit.filters.action")}
          value={filters.action ?? ALL}
          onChange={set("action")}
          options={[
            { id: ALL, label: t("audit.filters.anyAction") },
            ...AUDIT_ACTIONS.map((id) => ({ id, label: `${t(`audit.actions.${id}`)} · ${id}` })),
            ...(filters.action && !(AUDIT_ACTIONS as readonly string[]).includes(filters.action)
              ? [{ id: filters.action, label: filters.action }]
              : []),
          ]}
        />
        <SelectField
          size="sm"
          className="w-44"
          label={t("audit.filters.target")}
          value={filters.target_type ?? ALL}
          onChange={set("target_type")}
          options={[
            { id: ALL, label: t("audit.filters.anyTarget") },
            ...TARGET_TYPES.map((id) => ({ id, label: t(`audit.targets.${id}`) })),
            ...(filters.target_type && !(TARGET_TYPES as readonly string[]).includes(filters.target_type)
              ? [{ id: filters.target_type, label: filters.target_type }]
              : []),
          ]}
        />
        {filters.target_id && (
          <Chip color="soft" className="h-8 gap-1">
            {t("audit.filters.targetId", { id: short(filters.target_id) })}
            <button
              type="button"
              aria-label={t("audit.filters.clearTargetId")}
              className="rounded-sm text-foreground-icon-tertiary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              onClick={() => setFilters({ ...filters, target_id: null })}
            >
              <RiCloseLine className="size-4" aria-hidden />
            </button>
          </Chip>
        )}
        {filtered && (
          <Button variant="ghost" size="small" leadingIcon={RiFilterOffLine} onClick={() => setFilters(NO_FILTERS)}>
            {t("materials.clearFilters")}
          </Button>
        )}
      </div>
      {logs.isPending ? (
        <Skeleton className="h-[420px]" />
      ) : logs.isError ? (
        <ErrorState error={logs.error} onRetry={() => void logs.refetch()} />
      ) : logs.data.items.length === 0 ? (
        <EmptyState
          icon={filtered ? RiFilterOffLine : RiHistoryLine}
          title={filtered ? t("audit.noMatch") : t("audit.empty")}
          action={
            filtered ? (
              <Button variant="secondary" size="small" onClick={() => setFilters(NO_FILTERS)}>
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
          setFilters({ ...NO_FILTERS, target_type: entry.target_type, target_id: entry.target_id });
        }}
        onFilterActor={(entry) => {
          setOpen(null);
          setFilters({ ...NO_FILTERS, actor_id: entry.actor_id });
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
    if (type === "content") return { name: typeLabel, sub: short(id), href: `/contents/${id}` };
    if (type === "publish_job") return { name: typeLabel, sub: short(id), href: `/publish/${id}` };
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
    if (typeof meta.kind === "string") {
      const prefix = entry.target_type === "channel" ? "channels.kind" : "materials.kind";
      out.push(labelOr(t, `${prefix}.${meta.kind}`, meta.kind));
    }
    if (Array.isArray(meta.fields)) {
      const names = meta.fields.map((field) => labelOr(t, `fields.${String(field)}`, String(field)));
      out.push(t("audit.meta.fields", { fields: names.join(t("common.listSeparator")) }));
    }
    return out;
  }

  return { actor, target, details };
}

function AuditRow({ entry, lookup }: { entry: AuditLog; lookup: Lookup }) {
  const { t, locale } = useI18n();
  const describe = useDescribe(lookup);
  const actor = describe.actor(entry);
  const target = describe.target(entry);
  const details = describe.details(entry);
  const via = typeof entry.meta.via === "string" ? VIA[entry.meta.via] : undefined;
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
          <span className={cx("text-body-2-medium", entry.action === "auth.login_failed" ? "text-text-error-primary" : "text-text-primary")}>
            {labelOr(t, `audit.actions.${entry.action}`, entry.action)}
          </span>
          <span className="font-mono text-caption-1-regular text-text-tertiary">{entry.action}</span>
        </span>
      </TableCell>
      <TableCell>
        <span className="flex flex-col gap-0.5">
          <span className="text-body-2-regular text-text-secondary">{target.name}</span>
          {target.sub && <span className="max-w-[180px] truncate text-caption-1-regular text-text-tertiary">{target.sub}</span>}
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
}: {
  entry: AuditLog | null;
  lookup: Lookup;
  onClose: () => void;
  onFilterTarget: (entry: AuditLog) => void;
  onFilterActor: (entry: AuditLog) => void;
}) {
  const { t, locale } = useI18n();
  const describe = useDescribe(lookup);
  if (!entry) return null;
  const actor = describe.actor(entry);
  const target = describe.target(entry);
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
            <AppLink href={target.href} className="rounded-sm text-status-blue-text underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring" onClick={onClose}>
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
                  {typeof value === "string" ? value : JSON.stringify(value)}
                </dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </Drawer>
  );
}
