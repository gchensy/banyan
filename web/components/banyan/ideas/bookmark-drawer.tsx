"use client";

import { RiDeleteBinLine, RiExternalLinkLine, RiLightbulbLine } from "@remixicon/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, errorMessage } from "@/lib/api";
import { formatDate, parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, OTHER_PLATFORM, platformName, type Bookmark, type Idea, type Platform } from "@/lib/queries";

import { formatCount, METRIC_FIELDS } from "../analytics/numbers";
import { AppLink } from "../link";
import { PlatformMark } from "../platform-mark";
import { ConfirmDelete } from "../ui/confirm";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { Skeleton } from "../ui/states";
import { BookmarkStatusChip } from "./labels";

interface Breakdown {
  hook: string;
  structure: string;
  takeaway: string;
  topics: string;
}

const breakdownOf = (b: Bookmark): Breakdown => ({
  hook: b.hook,
  structure: b.structure,
  takeaway: b.takeaway,
  topics: b.topics.join(", "),
});

/**
 * One bookmark and its breakdown (docs/07 §8): how the first line hooks, how it unfolds, the reusable
 * takeaway. Filling these moves an `inbox` bookmark to `analyzed` (the server decides). "To idea"
 * makes an idea from it, or returns the one it already became.
 */
export function BookmarkDrawer({
  id,
  platforms,
  onClose,
}: {
  id: string;
  platforms: Platform[];
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const bookmark = useQuery({
    queryKey: ["bookmarks", "one", id] as const,
    queryFn: ({ signal }) => api<Bookmark>(`/bookmarks/${encodeURIComponent(id)}`, { signal }),
  });
  const data = bookmark.data;
  const platform = data ? platforms.find((p) => p.code === data.platform_code) : undefined;

  return (
    <Drawer
      isOpen
      onClose={onClose}
      title={data ? data.title || data.url : t("bookmarks.title")}
    >
      {bookmark.isPending ? (
        <Skeleton className="h-64" />
      ) : !data ? (
        <FormError message={errorMessage(bookmark.error, t)} />
      ) : (
        <>
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2 text-body-2-regular text-text-secondary">
              {data.platform_code === OTHER_PLATFORM ? (
                <span>{t("bookmarks.otherPlatform")}</span>
              ) : (
                <span className="flex items-center gap-1.5">
                  <PlatformMark code={data.platform_code} platform={platform} size="sm" />
                  {platformName(platform, data.platform_code, locale)}
                </span>
              )}
              {data.author && <span>· {data.author}</span>}
              <BookmarkStatusChip status={data.status} />
            </div>
            <a
              href={data.url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-w-0 items-center gap-1 self-start text-body-2-medium text-text-primary underline underline-offset-2"
            >
              <RiExternalLinkLine className="size-4 shrink-0" aria-hidden />
              <span className="truncate">{t("bookmarks.openSource")}</span>
            </a>
            {data.excerpt && (
              <blockquote className="max-h-56 overflow-y-auto whitespace-pre-wrap break-words rounded-xl border-s-2 border-separator-border bg-background-tertiary-default px-3 py-2 text-body-2-regular text-text-primary">
                {data.excerpt}
              </blockquote>
            )}
            {Object.keys(data.metrics).length > 0 && (
              <dl className="flex flex-wrap gap-x-4 gap-y-1 text-caption-1-regular text-text-secondary">
                {METRIC_FIELDS.filter((name) => data.metrics[name] != null).map((name) => {
                  const own = platform?.metric_labels[name];
                  return (
                    <div key={name} className="flex gap-1">
                      <dt>{own ? (locale === "en" ? own.en : own.zh) : t(`metrics.field.${name}`)}</dt>
                      <dd className="tabular-nums text-text-primary">{formatCount(data.metrics[name], locale)}</dd>
                    </div>
                  );
                })}
              </dl>
            )}
            <span className="text-caption-1-regular text-text-tertiary">
              {t("bookmarks.savedOn", { date: formatDate(data.created_at, locale) })}
            </span>
          </div>
          <BreakdownForm key={data.updated_at} bookmark={data} onDeleted={onClose} />
        </>
      )}
    </Drawer>
  );
}

function BreakdownForm({ bookmark, onDeleted }: { bookmark: Bookmark; onDeleted: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [fields, setFields] = useState<Breakdown>(() => breakdownOf(bookmark));
  const [busy, setBusy] = useState<"save" | "idea" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [idea, setIdea] = useState<Idea | null>(null);
  const [deleting, setDeleting] = useState(false);
  const set = (name: keyof Breakdown) => (value: string) => setFields((previous) => ({ ...previous, [name]: value }));
  const before = breakdownOf(bookmark);
  const dirty = (Object.keys(fields) as (keyof Breakdown)[]).some((name) => fields[name] !== before[name]);

  async function refresh() {
    await client.invalidateQueries({ queryKey: keys.bookmarksAll });
  }

  async function save() {
    setBusy("save");
    setError(null);
    try {
      const changes: Record<string, unknown> = {};
      for (const name of ["hook", "structure", "takeaway"] as const) {
        if (fields[name] !== before[name]) changes[name] = fields[name];
      }
      if (fields.topics !== before.topics) changes.topics = parseTags(fields.topics);
      await api(`/bookmarks/${bookmark.id}`, { method: "PATCH", body: changes });
      await refresh();
      notify(t("bookmarks.saved"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(null);
    }
  }

  async function toIdea() {
    setBusy("idea");
    setError(null);
    try {
      const made = await api<Idea>(`/bookmarks/${bookmark.id}/to-idea`, { method: "POST", body: {} });
      setIdea(made);
      await refresh();
      void client.invalidateQueries({ queryKey: keys.ideasAll });
      notify(t("bookmarks.toIdeaDone"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="flex flex-col gap-4" aria-label={t("bookmarks.breakdown.title")}>
      <div className="flex flex-col gap-1">
        <h3 className="text-headline-medium text-text-primary">{t("bookmarks.breakdown.title")}</h3>
        <p className="text-caption-1-regular text-text-tertiary">{t("bookmarks.breakdown.hint")}</p>
      </div>
      <Textarea label={t("bookmarks.breakdown.hook")} value={fields.hook} onChange={set("hook")} rows={2} autoResize maxRows={6} />
      <Textarea
        label={t("bookmarks.breakdown.structure")}
        value={fields.structure}
        onChange={set("structure")}
        rows={3}
        autoResize
        maxRows={10}
      />
      <Textarea
        label={t("bookmarks.breakdown.takeaway")}
        value={fields.takeaway}
        onChange={set("takeaway")}
        rows={2}
        autoResize
        maxRows={6}
      />
      <Input label={t("fields.topics")} hint={t("materials.tagsHint")} value={fields.topics} onChange={set("topics")} />
      <FormError message={error} />
      {(idea || bookmark.idea_id) && (
        <AppLink
          href="/ideas"
          className="inline-flex items-center gap-1.5 self-start rounded-lg text-body-2-medium text-text-primary underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
        >
          <RiLightbulbLine className="size-4" aria-hidden />
          {idea ? t("bookmarks.ideaLink", { title: idea.title }) : t("bookmarks.ideaLinked")}
        </AppLink>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-3">
        <Button variant="secondary" size="small" leadingIcon={RiDeleteBinLine} onClick={() => setDeleting(true)}>
          {t("common.delete")}
        </Button>
        <div className="flex gap-2">
          <Button
            variant="secondary"
            size="small"
            leadingIcon={RiLightbulbLine}
            disabled={busy !== null}
            onClick={() => void toIdea()}
          >
            {t("bookmarks.toIdea")}
          </Button>
          <Button size="small" disabled={!dirty || busy !== null} onClick={() => void save()}>
            {busy === "save" ? t("common.saving") : t("common.save")}
          </Button>
        </div>
      </div>
      <ConfirmDelete
        isOpen={deleting}
        onClose={() => setDeleting(false)}
        title={t("bookmarks.deleteTitle")}
        description={t("bookmarks.deleteBody")}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          await api(`/bookmarks/${bookmark.id}`, { method: "DELETE" });
          await refresh();
          notify(t("bookmarks.deleted"));
          onDeleted();
        }}
      />
    </section>
  );
}
