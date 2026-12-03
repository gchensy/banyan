"use client";

import {
  RiAddLine,
  RiArchiveLine,
  RiArrowLeftLine,
  RiDeleteBinLine,
  RiInboxUnarchiveLine,
  RiMore2Fill,
  RiRobot2Line,
  RiSendPlaneLine,
} from "@remixicon/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Dropdown, DropdownDivider, DropdownItem, DropdownPopover, DropdownTrigger } from "@/components/base/dropdown/dropdown";
import { Tab, TabList, TabPanel, Tabs } from "@/components/base/tabs/tabs";
import { api, ApiError, errorMessage, type Schemas } from "@/lib/api";
import { formatRelative, parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  useContent,
  useMe,
  usePlatforms,
  type Content,
  type ContentType,
  type Issue,
  type Platform,
  type Validation,
  type Variant,
} from "@/lib/queries";
import { composeBody, countText, plainLength, type ContentRules } from "@/lib/rules";
import { useDebounced } from "@/lib/use-debounced";

import { ContentPerformance } from "../analytics/content-performance";
import { ChecksPanel } from "../contents/checks-panel";
import { CountBar } from "../contents/count-bar";
import {
  draftFrom,
  draftFromMaster,
  sameAsBase,
  variantInput,
  type Draft,
  type VariantEdit,
} from "../contents/draft";
import { issueTarget } from "../contents/issues";
import { ContentStatusChip, contentTypeLabel, StatusDotMark, VARIANT_STATUS } from "../contents/labels";
import { MasterPanel, masterChanges, masterFrom, type MasterFields } from "../contents/master-panel";
import { MergeDialog } from "../contents/merge-dialog";
import { VariantPanel, type FieldRefs } from "../contents/variant-panel";
import { appLink, navigate } from "../link";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { PublishDialog } from "../publish/publish-dialog";
import type { ScreenProps } from "../routes";
import { ConfirmDelete } from "../ui/confirm";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { ErrorState, Skeleton } from "../ui/states";

const VALIDATE_DEBOUNCE_MS = 500;

function usesTitle(rules: ContentRules | undefined): boolean {
  return Boolean(rules && (rules.title_required || rules.title_max !== null));
}

/** Variants in registry order (the order of `GET /platforms`), unknown platforms last. */
function ordered(variants: Variant[], platforms: Platform[]): Variant[] {
  const rank = (code: string) => {
    const i = platforms.findIndex((p) => p.code === code);
    return i === -1 ? platforms.length : i;
  };
  return [...variants].sort((a, b) => rank(a.platform_code) - rank(b.platform_code));
}

type Check = Schemas["CheckOut"];

/**
 * The unsaved draft checked as it is typed: `POST …/validate` with the draft, debounced, so the
 * issues, the count and the rendered body match what a save would store (docs/05 §3). Nothing is
 * sent while the draft equals the saved variant: its stored validation is the answer then.
 *
 * docs/13 §1.1 (resource budget): at most one request per pause in typing, and a request whose text
 * has already changed is aborted (the query's AbortSignal goes through `api()`), not awaited.
 */
function useLiveValidation(contentId: string, platform: string | null, body: string | null) {
  const client = useQueryClient();
  const debounced = useDebounced(body, VALIDATE_DEBOUNCE_MS);
  const enabled = body !== null && debounced !== null && platform !== null;
  const query = useQuery({
    queryKey: ["validate", contentId, platform, debounced],
    queryFn: ({ signal }) =>
      api<Check>(`/contents/${encodeURIComponent(contentId)}/variants/${platform}/validate`, {
        method: "POST",
        body: JSON.parse(debounced ?? "{}") as Record<string, unknown>,
        signal,
      }),
    enabled,
    staleTime: 60_000,
    retry: false,
    // Keep showing the last answer for this platform while the next one is on its way.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === platform ? previous : undefined,
  });

  // The text moved on: the answer on its way is for old text, so drop the request.
  useEffect(() => {
    if (body !== debounced) {
      void client.cancelQueries({ queryKey: ["validate", contentId, platform, debounced], exact: true });
    }
  }, [body, debounced, client, contentId, platform]);
  // …and if the text comes back to exactly that before the pause ends, ask again.
  const { refetch } = query;
  const dropped = enabled && body === debounced && query.fetchStatus === "idle" && !query.isFetched;
  useEffect(() => {
    if (dropped) void refetch();
  }, [dropped, refetch]);

  return {
    check: body === null ? null : (query.data ?? null),
    checking: body !== null && (body !== debounced || query.isFetching),
    error: body !== null && query.isError ? query.error : null,
    /** The answer is for exactly what is on screen. */
    current: body !== null && body === debounced && !query.isPlaceholderData && query.isSuccess,
  };
}

/** `/contents/[id]`: the three-column editor — master, variants, checks (docs/05 §2, docs/10 §4). */
export function ContentEditorScreen({ params }: ScreenProps) {
  const id = params.id;
  const { t } = useI18n();
  const content = useContent(id);
  const platforms = usePlatforms();

  if (content.isPending || platforms.isPending) {
    return (
      <>
        <Skeleton className="h-12 w-1/3" />
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_minmax(0,1fr)]">
          <Skeleton className="h-[480px]" />
          <Skeleton className="h-[480px]" />
          <Skeleton className="h-[480px]" />
        </div>
      </>
    );
  }
  if (content.isError || platforms.isError) {
    return (
      <>
        <PageHeader
          title={t("editor.titleFallback")}
          actions={
            <ButtonLink variant="secondary" size="small" leadingIcon={RiArrowLeftLine} {...appLink("/contents")}>
              {t("common.back")}
            </ButtonLink>
          }
        />
        <ErrorState
          error={content.error ?? platforms.error}
          onRetry={() => {
            void content.refetch();
            void platforms.refetch();
          }}
        />
      </>
    );
  }
  return <Editor content={content.data} platforms={platforms.data} />;
}

function Editor({ content, platforms }: { content: Content; platforms: Platform[] }) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const me = useMe();
  const id = content.id;
  const variants = useMemo(() => ordered(content.variants, platforms), [content.variants, platforms]);
  const typeName = useCallback((type: string) => t(contentTypeLabel(type as ContentType)), [t]);

  const [active, setActive] = useState<string | null>(() => {
    const wanted = new URLSearchParams(window.location.search).get("platform");
    return wanted && content.variants.some((v) => v.platform_code === wanted) ? wanted : null;
  });
  const activeCode = variants.some((v) => v.platform_code === active) ? active : (variants[0]?.platform_code ?? null);
  const [edits, setEdits] = useState<Record<string, VariantEdit>>({});
  const [master, setMaster] = useState<MasterFields | null>(null);
  const [busy, setBusy] = useState<"master" | "variant" | "review" | "type" | null>(null);
  const [errors, setErrors] = useState<{ master?: string; variant?: string; review?: string }>({});
  const [merging, setMerging] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [copying, setCopying] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [newType, setNewType] = useState<ContentType | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const refs = useRef<FieldRefs>(new Map());

  const setContent = useCallback(
    (next: Content) => {
      client.setQueryData(keys.content(id), next);
      void client.invalidateQueries({ queryKey: keys.contentsAll, predicate: (q) => q.queryKey[1] === "list" });
    },
    [client, id],
  );
  const replaceVariant = useCallback(
    (saved: Variant) => {
      const current = client.getQueryData<Content>(keys.content(id));
      if (!current) return;
      const others = current.variants.filter((v) => v.platform_code !== saved.platform_code);
      setContent({ ...current, variants: [...others, saved] });
    },
    [client, id, setContent],
  );

  // An edit that no longer differs from what it started from is dropped, so the variant follows the
  // server again (after a save elsewhere, an approval, a refetch).
  useEffect(() => {
    setEdits((previous) => {
      const kept = Object.entries(previous).filter(([, edit]) => !sameAsBase(edit.draft, edit.base));
      return kept.length === Object.keys(previous).length ? previous : Object.fromEntries(kept);
    });
  }, [content]);

  function view(variant: Variant) {
    const edit = edits[variant.platform_code];
    const base = edit?.base ?? variant;
    const draft = edit?.draft ?? draftFrom(variant);
    const dirty = edit ? !sameAsBase(edit.draft, edit.base) : false;
    return { variant, base, draft, dirty, stale: dirty && base.version !== variant.version };
  }

  const current = variants.find((v) => v.platform_code === activeCode) ?? null;
  const currentView = current ? view(current) : null;
  const platform = platforms.find((p) => p.code === activeCode);
  const rules = platform?.content_types[content.content_type];
  const live = useLiveValidation(
    id,
    activeCode,
    currentView?.dirty ? JSON.stringify(variantInput(currentView.draft, currentView.base)) : null,
  );
  const validation: Validation | null = currentView?.dirty ? (live.check ?? current?.validation ?? null) : (current?.validation ?? null);
  const issues: Issue[] = validation?.issues ?? [];
  /** The server's answer for exactly the draft on screen, when there is one. */
  const liveCheck = currentView?.dirty && live.current ? live.check : null;

  /**
   * The body count: the server's (the saved variant's, or the live check's when it is for what is on
   * screen); `lib/rules.ts` only bridges the keystrokes in between.
   */
  function bodyCount(v: ReturnType<typeof view>): number {
    if (liveCheck && v.variant.platform_code === activeCode) return liveCheck.word_count.body ?? 0;
    if (!v.dirty && typeof v.variant.word_count.body === "number") return v.variant.word_count.body;
    const r = platforms.find((p) => p.code === v.variant.platform_code)?.content_types[content.content_type];
    if (!r) return 0;
    return countText(composeBody(v.draft.body, parseTags(v.draft.tags), r.tag_syntax), r.body_counter);
  }

  function titleCount(v: ReturnType<typeof view>): number {
    if (liveCheck) return liveCheck.word_count.title ?? 0;
    if (!v.dirty && typeof v.variant.word_count.title === "number") return v.variant.word_count.title;
    return plainLength(v.draft.title.trim());
  }

  /** What gets posted, the same way: the server's rendering when it is for what is on screen. */
  function renderedBody(v: ReturnType<typeof view>): string {
    if (liveCheck) return liveCheck.rendered_body;
    if (!v.dirty) return v.variant.rendered_body;
    return composeBody(v.draft.body, parseTags(v.draft.tags), rules?.tag_syntax ?? "list");
  }

  const masterFields = master ?? masterFrom(content);
  const masterDirty = master !== null && Object.keys(masterChanges(master, content)).length > 0;
  const anyDirty = masterDirty || variants.some((v) => view(v).dirty);

  function updateDraft(variant: Variant, update: (draft: Draft) => Draft) {
    setEdits((previous) => {
      const edit = previous[variant.platform_code] ?? { base: variant, draft: draftFrom(variant) };
      return { ...previous, [variant.platform_code]: { base: edit.base, draft: update(edit.draft) } };
    });
  }

  function selectPlatform(code: string) {
    setActive(code);
    setErrors((e) => ({ ...e, variant: undefined, review: undefined }));
    const url = new URL(window.location.href);
    url.searchParams.set("platform", code);
    navigate(url.pathname + url.search, { replace: true });
  }

  async function refetch() {
    await client.invalidateQueries({ queryKey: keys.content(id) });
  }

  async function saveVariant() {
    if (!current || !currentView?.dirty || currentView.stale || busy) return;
    const { base, draft } = currentView;
    const code = current.platform_code;
    setBusy("variant");
    setErrors((e) => ({ ...e, variant: undefined }));
    try {
      const saved = await api<Variant>(`/contents/${encodeURIComponent(id)}/variants/${code}`, {
        method: "PUT",
        body: variantInput(draft, base),
        headers: { "If-Match": String(base.version) },
      });
      // Keystrokes typed while saving stay a draft, now on top of the saved version.
      setEdits((previous) => {
        const edit = previous[code];
        if (!edit || edit.draft === draft) {
          const rest = { ...previous };
          delete rest[code];
          return rest;
        }
        return { ...previous, [code]: { base: saved, draft: edit.draft } };
      });
      replaceVariant(saved);
      notify(t(saved.status === "valid" ? "editor.savedValid" : "editor.savedDraft"));
    } catch (error) {
      if (error instanceof ApiError && error.code === "VERSION_CONFLICT") {
        // The banner and the merge prompt take it from here; nothing was written.
        await refetch();
      } else {
        setErrors((e) => ({ ...e, variant: errorMessage(error, t) }));
      }
    } finally {
      setBusy(null);
    }
  }

  async function saveMaster() {
    if (!master || !masterDirty || busy) return;
    setBusy("master");
    setErrors((e) => ({ ...e, master: undefined }));
    try {
      const sent = master;
      const saved = await api<Content>(`/contents/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: masterChanges(sent, content),
      });
      setContent(saved);
      setMaster((now) => (now === sent ? null : now));
      notify(t("editor.master.saved"));
    } catch (error) {
      setErrors((e) => ({ ...e, master: errorMessage(error, t) }));
    } finally {
      setBusy(null);
    }
  }

  async function changeType(type: ContentType) {
    setBusy("type");
    try {
      const saved = await api<Content>(`/contents/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: { content_type: type },
      });
      setContent(saved);
      notify(t("editor.master.typeChanged", { type: typeName(type) }));
      setNewType(null);
    } catch (error) {
      setErrors((e) => ({ ...e, master: typeError(error) }));
      setNewType(null);
    } finally {
      setBusy(null);
    }
  }

  function typeError(error: unknown): string {
    if (error instanceof ApiError && error.code === "UNSUPPORTED_CONTENT_TYPE") {
      const details = error.details as { platform?: string; content_type?: string } | undefined;
      const code = details?.platform ?? "";
      return t("editor.master.typeUnsupported", {
        platform: platformName(platforms.find((p) => p.code === code), code, locale),
        type: typeName(details?.content_type ?? ""),
      });
    }
    return errorMessage(error, t);
  }

  /** Approve exactly the version on screen; shown as approved at once, put back if refused. */
  async function review(action: "approve" | "unapprove") {
    if (!current || busy) return;
    const before = client.getQueryData<Content>(keys.content(id));
    setBusy("review");
    setErrors((e) => ({ ...e, review: undefined }));
    replaceVariant({ ...current, status: action === "approve" ? "approved" : "valid" });
    try {
      const saved = await api<Variant>(`/contents/${encodeURIComponent(id)}/variants/${current.platform_code}/${action}`, {
        method: "POST",
        headers: action === "approve" ? { "If-Match": String(current.version) } : undefined,
      });
      replaceVariant(saved);
      notify(t(action === "approve" ? "editor.review.approved" : "editor.review.unapproved"));
    } catch (error) {
      if (before) client.setQueryData(keys.content(id), before);
      setErrors((e) => ({
        ...e,
        review:
          error instanceof ApiError && error.code === "VERSION_CONFLICT"
            ? t("editor.review.changed")
            : errorMessage(error, t),
      }));
      await refetch();
    } finally {
      setBusy(null);
    }
  }

  async function addPlatform(code: string) {
    setAddOpen(false);
    try {
      // Version 0 is "not there yet": the first write adds the platform (docs/09 §2).
      const added = await api<Variant>(`/contents/${encodeURIComponent(id)}/variants/${code}`, {
        method: "PUT",
        body: { title: "", body: "" },
        headers: { "If-Match": "0" },
      });
      replaceVariant(added);
      selectPlatform(code);
    } catch (error) {
      if (error instanceof ApiError && error.code === "VERSION_CONFLICT") await refetch();
      setErrors((e) => ({ ...e, variant: errorMessage(error, t) }));
    }
  }

  function locate(issue: Issue) {
    const target = issueTarget(issue);
    const key =
      target.field === "thread" && target.index !== null ? `thread-${target.index}` : target.field === "other" ? "body" : target.field;
    const element = refs.current.get(key) ?? refs.current.get("body");
    if (!element) return;
    element.scrollIntoView({ block: "center", behavior: "smooth" });
    element.focus({ preventScroll: true });
    // A word-list hit carries its offset in that field: select the word itself.
    const offset = issue.params.offset;
    const term = issue.params.term;
    if (
      typeof offset === "number" &&
      typeof term === "string" &&
      (element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement) &&
      offset + term.length <= element.value.length
    ) {
      element.setSelectionRange(offset, offset + term.length);
    }
  }

  // ⌘S saves what changed; ⌘1–9 switch platform tabs (docs/10 §7).
  const shortcuts = useRef({ save: () => {}, select: (_: number) => {} });
  shortcuts.current = {
    save: () => {
      if (masterDirty) void saveMaster();
      if (currentView?.dirty) void saveVariant();
    },
    select: (index: number) => {
      const code = variants[index]?.platform_code;
      if (code) selectPlatform(code);
    },
  };
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      if (event.key === "s") {
        event.preventDefault();
        shortcuts.current.save();
      } else if (/^[1-9]$/.test(event.key)) {
        event.preventDefault();
        shortcuts.current.select(Number(event.key) - 1);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Closing or reloading the tab with unsaved edits asks first.
  useEffect(() => {
    if (!anyDirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [anyDirty]);

  const addable = platforms.filter(
    (p) => p.content_types[content.content_type] && !variants.some((v) => v.platform_code === p.code),
  );
  const archived = content.status === "archived";

  async function setArchived(next: boolean) {
    setMenuOpen(false);
    try {
      const saved = await api<Content>(`/contents/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: { status: next ? "archived" : "draft" },
      });
      setContent(saved);
      notify(t(next ? "editor.archived" : "editor.restored"));
    } catch (error) {
      setErrors((e) => ({ ...e, master: errorMessage(error, t) }));
    }
  }

  return (
    <>
      <PageHeader
        title={content.title || t("contents.untitled")}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <ContentStatusChip status={content.status} />
            <span>{typeName(content.content_type)}</span>
            <span aria-hidden>·</span>
            <span>{t("editor.updated", { time: formatRelative(content.updated_at, locale) })}</span>
          </span>
        }
        actions={
          <>
            <ButtonLink variant="secondary" size="small" leadingIcon={RiArrowLeftLine} {...appLink("/contents")}>
              {t("common.back")}
            </ButtonLink>
            <Button
              size="small"
              leadingIcon={RiSendPlaneLine}
              disabled={!variants.some((v) => v.status === "approved") || archived}
              onClick={() => setPublishing(true)}
            >
              {t("editor.publish")}
            </Button>
            <Dropdown isOpen={menuOpen} onOpenChange={setMenuOpen}>
              <DropdownTrigger
                aria-label={t("editor.contentMenu")}
                className="inline-flex size-8 shrink-0 items-center justify-center rounded-2lg border border-border-button-default bg-background-primary-default text-foreground-icon-primary shadow-xs hover:bg-background-primary-hover"
              >
                <RiMore2Fill className="size-4" aria-hidden />
              </DropdownTrigger>
              <DropdownPopover aria-label={t("editor.contentMenu")} placement="bottom end">
                {archived ? (
                  <DropdownItem onSelect={() => void setArchived(false)}>
                    <RiInboxUnarchiveLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                    {t("editor.restore")}
                  </DropdownItem>
                ) : (
                  <DropdownItem onSelect={() => void setArchived(true)}>
                    <RiArchiveLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                    {t("editor.archive")}
                  </DropdownItem>
                )}
                <DropdownDivider />
                <DropdownItem
                  className="text-text-destructive"
                  onSelect={() => {
                    setMenuOpen(false);
                    setDeleting(true);
                  }}
                >
                  <RiDeleteBinLine className="size-5" aria-hidden />
                  {t("common.delete")}
                </DropdownItem>
              </DropdownPopover>
            </Dropdown>
          </>
        }
      />

      {/* Below xl the variant and its checks come first, side by side from lg; the master draft follows. */}
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] xl:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_minmax(0,1fr)]">
        <Panel title={t("editor.master.title")} className="order-3 lg:col-span-2 xl:order-none xl:col-span-1">
          <MasterPanel
            content={content}
            fields={masterFields}
            dirty={masterDirty}
            saving={busy === "master" || busy === "type"}
            error={errors.master ?? null}
            onChange={setMaster}
            onSave={() => void saveMaster()}
            onTypeChange={(type) => {
              setErrors((e) => ({ ...e, master: undefined }));
              // The registry already says which platforms cannot take the new type: say so before asking.
              const blocked = variants.find((v) => !platforms.find((p) => p.code === v.platform_code)?.content_types[type]);
              if (blocked) {
                const p = platforms.find((x) => x.code === blocked.platform_code);
                setErrors((e) => ({
                  ...e,
                  master: t("editor.master.typeUnsupported", {
                    platform: platformName(p, blocked.platform_code, locale),
                    type: typeName(type),
                  }),
                }));
              } else if (variants.every((v) => v.status === "empty")) {
                // An empty content has nothing to re-check: no need to ask.
                void changeType(type);
              } else {
                setNewType(type);
              }
            }}
          />
        </Panel>

        <Panel
          className="order-1 xl:order-none"
          title={
            <span className="flex items-center justify-between gap-2">
              {t("editor.variants")}
              <Dropdown isOpen={addOpen} onOpenChange={setAddOpen}>
                <DropdownTrigger
                  isDisabled={addable.length === 0}
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-button-default bg-background-primary-default px-2 text-body-2-medium text-text-primary shadow-xs hover:bg-background-primary-hover disabled:cursor-not-allowed disabled:text-text-tertiary"
                >
                  <RiAddLine className="size-4" aria-hidden />
                  {t("editor.addPlatform")}
                </DropdownTrigger>
                <DropdownPopover aria-label={t("editor.addPlatform")} placement="bottom end">
                  {addable.map((p) => (
                    <DropdownItem key={p.code} onSelect={() => void addPlatform(p.code)}>
                      <PlatformMark code={p.code} platform={p} size="sm" />
                      {platformName(p, p.code, locale)}
                    </DropdownItem>
                  ))}
                </DropdownPopover>
              </Dropdown>
            </span>
          }
        >
          {variants.length === 0 || !current || !currentView ? (
            <p className="text-body-regular text-text-tertiary">{t("editor.noVariants")}</p>
          ) : (
            <Tabs selectedKey={activeCode ?? undefined} onSelectionChange={(key) => selectPlatform(String(key))}>
              <TabList aria-label={t("editor.variants")} className="overflow-x-auto">
                {variants.map((variant) => {
                  const v = view(variant);
                  const p = platforms.find((x) => x.code === variant.platform_code);
                  const r = p?.content_types[content.content_type];
                  return (
                    <Tab key={variant.platform_code} id={variant.platform_code}>
                      <span className="flex flex-col gap-1">
                        <span className="flex items-center gap-1.5">
                          <StatusDotMark status={variant.status} />
                          {platformName(p, variant.platform_code, locale)}
                          {v.dirty && <span aria-label={t("editor.unsavedShort")} className="text-status-yellow-text">•</span>}
                          {variant.agent_modified_at && (
                            <RiRobot2Line className="size-3.5 text-status-purple-text" aria-label={t("editor.agentEdited")} />
                          )}
                          <span className="sr-only">{t(VARIANT_STATUS[variant.status].label)}</span>
                        </span>
                        {r?.body_max ? (
                          <CountBar compact count={bodyCount(v)} max={r.body_max} label={t("editor.count.body")} />
                        ) : null}
                        <TargetMarks targets={variant.targets} />
                      </span>
                    </Tab>
                  );
                })}
              </TabList>
              {variants.map((variant) => (
                <TabPanel key={variant.platform_code} id={variant.platform_code}>
                  {variant.platform_code === activeCode && (
                    <VariantPanel
                      variant={variant}
                      draft={currentView.draft}
                      dirty={currentView.dirty}
                      stale={currentView.stale}
                      rules={rules}
                      issues={issues}
                      bodyCount={bodyCount(currentView)}
                      titleCount={titleCount(currentView)}
                      saving={busy === "variant"}
                      error={errors.variant ?? null}
                      refs={refs.current}
                      typeName={typeName}
                      onChange={(update) => updateDraft(variant, update)}
                      onSave={() => void saveVariant()}
                      onCopyMaster={() => {
                        const d = currentView.draft;
                        if (d.title.trim() || d.body.trim() || d.tags.trim()) setCopying(true);
                        else updateDraft(variant, (draft) => draftFromMaster(content, draft, usesTitle(rules)));
                      }}
                      onRemove={() => setRemoving(true)}
                      onMerge={() => setMerging(true)}
                      onDiscard={() =>
                        setEdits((previous) => {
                          const rest = { ...previous };
                          delete rest[variant.platform_code];
                          return rest;
                        })
                      }
                    />
                  )}
                </TabPanel>
              ))}
            </Tabs>
          )}
        </Panel>

        {current && currentView ? (
          <ChecksPanel
            className="order-2 xl:order-none"
            variant={current}
            draft={currentView.draft}
            dirty={currentView.dirty}
            rules={rules}
            renderedBody={renderedBody(currentView)}
            validation={validation}
            checking={currentView.dirty && live.checking}
            checkError={live.error ? errorMessage(live.error, t) : null}
            reviewError={errors.review ?? null}
            reviewing={busy === "review"}
            meId={me.data?.user.id}
            typeName={typeName}
            onLocate={locate}
            onApprove={() => void review("approve")}
            onUnapprove={() => void review("unapprove")}
          />
        ) : (
          <Panel title={t("editor.checks.title")} className="order-2 xl:order-none">
            <p className="text-body-regular text-text-tertiary">{t("editor.noVariants")}</p>
          </Panel>
        )}
      </div>

      {content.published_at && <ContentPerformance contentId={content.id} />}

      {publishing && <PublishDialog content={content} platforms={platforms} onClose={() => setPublishing(false)} />}

      {merging && current && currentView && (
        <MergeDialog
          mine={currentView.draft}
          theirs={current}
          onClose={() => setMerging(false)}
          onApply={(merged) => {
            setEdits((previous) => ({ ...previous, [current.platform_code]: { base: current, draft: merged } }));
            setMerging(false);
          }}
        />
      )}

      {copying && current && (
        <Modal isOpen onClose={() => setCopying(false)} title={t("editor.copyConfirm.title")} description={t("editor.copyConfirm.body")}>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setCopying(false)}>
              {t("common.cancel")}
            </Button>
            <Button
              onClick={() => {
                updateDraft(current, (draft) => draftFromMaster(content, draft, usesTitle(rules)));
                setCopying(false);
              }}
            >
              {t("editor.copyConfirm.confirm")}
            </Button>
          </div>
        </Modal>
      )}

      {newType && (
        <Modal
          isOpen
          onClose={() => setNewType(null)}
          title={t("editor.master.typeConfirmTitle", { type: typeName(newType) })}
          description={t("editor.master.typeConfirmBody")}
        >
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setNewType(null)}>
              {t("common.cancel")}
            </Button>
            <Button disabled={busy === "type"} onClick={() => void changeType(newType)}>
              {t("editor.master.typeConfirm")}
            </Button>
          </div>
        </Modal>
      )}

      <ConfirmDelete
        isOpen={removing && current !== null}
        onClose={() => setRemoving(false)}
        title={t("editor.removeTitle", {
          platform: platformName(platform, activeCode ?? "", locale),
        })}
        description={t("editor.removeBody")}
        confirmLabel={t("editor.removePlatform")}
        onConfirm={async () => {
          if (!current) return;
          try {
            await api(`/contents/${encodeURIComponent(id)}/variants/${current.platform_code}`, {
              method: "DELETE",
              headers: { "If-Match": String(current.version) },
            });
          } catch (error) {
            if (error instanceof ApiError && error.code === "VERSION_CONFLICT") await refetch();
            throw error;
          }
          setEdits((previous) => {
            const rest = { ...previous };
            delete rest[current.platform_code];
            return rest;
          });
          const latest = client.getQueryData<Content>(keys.content(id));
          if (latest) setContent({ ...latest, variants: latest.variants.filter((v) => v.platform_code !== current.platform_code) });
          notify(t("editor.removed"));
        }}
      />

      <ConfirmDelete
        isOpen={deleting}
        onClose={() => setDeleting(false)}
        title={t("editor.deleteTitle", { title: content.title || t("contents.untitled") })}
        description={t("editor.deleteBody")}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          await api(`/contents/${encodeURIComponent(id)}`, { method: "DELETE" });
          client.removeQueries({ queryKey: keys.content(id) });
          await client.invalidateQueries({ queryKey: keys.contentsAll });
          notify(t("editor.deleted"));
          navigate("/contents");
        }}
      />
    </>
  );
}

/**
 * "已发 n / 失败 n" on a platform tab (docs/10 §4): from the variant's publish targets, which are not
 * the variant's own status.
 */
function TargetMarks({ targets }: { targets: Variant["targets"] }) {
  const { t } = useI18n();
  const published = targets?.success ?? 0;
  const failed = targets?.failed ?? 0;
  if (!published && !failed) return null;
  return (
    <span className="flex items-center gap-1.5 text-caption-2-medium">
      {published > 0 && <span className="text-status-lime-text">{t("editor.targets.published", { count: published })}</span>}
      {failed > 0 && <span className="text-text-error-primary">{t("editor.targets.failed", { count: failed })}</span>}
    </span>
  );
}
