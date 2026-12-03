"use client";

import { RiAddLine, RiBookmarkLine, RiExternalLinkLine, RiFilterOffLine, RiSearchLine } from "@remixicon/react";
import { useRef, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  BOOKMARK_STATUSES,
  OTHER_PLATFORM,
  platformName,
  useBookmarks,
  usePlatforms,
  type Bookmark,
  type BookmarkFilter,
  type BookmarkStatus,
  type Platform,
} from "@/lib/queries";
import { useDebounced } from "@/lib/use-debounced";
import { cx } from "@/utils/cx";

import { formatCount } from "../analytics/numbers";
import { BookmarkDrawer } from "../ideas/bookmark-drawer";
import { BookmarkForm } from "../ideas/bookmark-form";
import { BOOKMARK_STATUS, BookmarkStatusChip } from "../ideas/labels";
import { PageHeader } from "../page";
import { PlatformMark } from "../platform-mark";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 20;
const ALL = "all";

/** `/bookmarks`: other people's posts kept to learn from, with their breakdowns (docs/07 §8). */
export function BookmarksScreen() {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const results = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<BookmarkStatus | null>(null);
  const [platform, setPlatform] = useState<string | null>(null);
  const [topic, setTopic] = useState("");
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const debouncedQ = useDebounced(q.trim());
  const debouncedTopic = useDebounced(topic.trim().replace(/^#+/, ""));
  const filterKey = JSON.stringify([status, platform, debouncedQ, debouncedTopic]);
  const [paging, setPaging] = useState({ key: filterKey, page: 1 });
  const page = paging.key === filterKey ? paging.page : 1;
  const filter: BookmarkFilter = {
    status,
    platform,
    topic: debouncedTopic,
    q: debouncedQ,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const bookmarks = useBookmarks(filter);
  const filtered = Boolean(status || platform || debouncedQ || debouncedTopic);
  const total = bookmarks.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const list = platforms.data ?? [];

  function clearFilters() {
    setStatus(null);
    setPlatform(null);
    setTopic("");
    setQ("");
  }

  const addButton = (
    <Button size="small" leadingIcon={RiAddLine} disabled={!platforms.data} onClick={() => setAdding(true)}>
      {t("bookmarks.add")}
    </Button>
  );

  return (
    <>
      <PageHeader title={t("bookmarks.title")} subtitle={t("bookmarks.subtitle")} actions={addButton} />
      <section
        aria-label={t("materials.filters")}
        className="grid gap-3 px-1 sm:grid-cols-2 xl:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))]"
      >
        <Input
          aria-label={t("bookmarks.search")}
          placeholder={t("bookmarks.search")}
          leadingIcon={RiSearchLine}
          value={q}
          onChange={setQ}
          type="search"
          size="small"
        />
        <SelectField
          size="sm"
          value={status ?? ALL}
          onChange={(value) => setStatus(value === ALL ? null : (value as BookmarkStatus))}
          options={[
            { id: ALL, label: t("bookmarks.allStatuses") },
            ...BOOKMARK_STATUSES.map((id) => ({ id, label: t(BOOKMARK_STATUS[id].label) })),
          ]}
        />
        <SelectField
          size="sm"
          value={platform ?? ALL}
          onChange={(value) => setPlatform(value === ALL ? null : value)}
          options={[
            { id: ALL, label: t("contents.allPlatforms") },
            ...list.map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
            { id: OTHER_PLATFORM, label: t("bookmarks.otherPlatform") },
          ]}
        />
        <Input
          aria-label={t("ideas.topicFilter")}
          placeholder={t("ideas.topicFilter")}
          value={topic}
          onChange={setTopic}
          size="small"
        />
      </section>

      {bookmarks.isPending ? (
        <Skeleton className="h-[320px]" />
      ) : bookmarks.isError ? (
        <ErrorState error={bookmarks.error} onRetry={() => void bookmarks.refetch()} />
      ) : bookmarks.data.items.length === 0 ? (
        filtered ? (
          <EmptyState
            icon={RiFilterOffLine}
            title={t("bookmarks.noMatchTitle")}
            body={t("materials.noMatchBody")}
            action={
              <Button variant="secondary" size="small" onClick={clearFilters}>
                {t("materials.clearFilters")}
              </Button>
            }
          />
        ) : (
          <EmptyState icon={RiBookmarkLine} title={t("bookmarks.emptyTitle")} body={t("bookmarks.emptyBody")} action={addButton} />
        )
      ) : (
        <div ref={results} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("bookmarks.count", { count: total })}
          </span>
          <ul className={cx("flex flex-col gap-2", bookmarks.isPlaceholderData && "opacity-60 transition-opacity")}>
            {bookmarks.data.items.map((bookmark) => (
              <BookmarkRow key={bookmark.id} bookmark={bookmark} platforms={list} onOpen={() => setOpen(bookmark.id)} />
            ))}
          </ul>
          {totalPages > 1 && (
            <Pagination
              page={page}
              totalPages={totalPages}
              onChange={(next) => {
                setPaging({ key: filterKey, page: next });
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

      {adding && platforms.data && (
        <BookmarkForm
          platforms={platforms.data}
          onClose={() => setAdding(false)}
          onOpen={(id) => {
            setAdding(false);
            setOpen(id);
          }}
        />
      )}
      {open && <BookmarkDrawer key={open} id={open} platforms={list} onClose={() => setOpen(null)} />}
    </>
  );
}

function BookmarkRow({ bookmark, platforms, onOpen }: { bookmark: Bookmark; platforms: Platform[]; onOpen: () => void }) {
  const { t, locale } = useI18n();
  const platform = platforms.find((p) => p.code === bookmark.platform_code);
  const numbers = (["views", "likes", "saves"] as const).filter((name) => bookmark.metrics[name] != null);
  return (
    <li className="flex items-start gap-3 rounded-2xl bg-background-secondary-default p-3">
      {bookmark.platform_code === OTHER_PLATFORM ? (
        <span
          aria-hidden
          className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg border border-border-button-default bg-background-primary-default text-foreground-icon-tertiary"
        >
          <RiBookmarkLine className="size-4" />
        </span>
      ) : (
        <PlatformMark code={bookmark.platform_code} platform={platform} />
      )}
      <button
        type="button"
        onClick={onOpen}
        className="flex min-w-0 flex-1 flex-col gap-1 rounded-lg text-start outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
      >
        <span className="flex flex-wrap items-center gap-2">
          <span className="min-w-0 truncate text-body-medium text-text-primary">{bookmark.title || bookmark.url}</span>
          <BookmarkStatusChip status={bookmark.status} />
        </span>
        <span className="text-caption-1-regular text-text-tertiary">
          {[
            bookmark.platform_code === OTHER_PLATFORM ? t("bookmarks.otherPlatform") : platformName(platform, bookmark.platform_code, locale),
            bookmark.author,
            formatDate(bookmark.created_at, locale),
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
        {(bookmark.takeaway || bookmark.excerpt) && (
          <span className="line-clamp-2 text-body-2-regular text-text-secondary">
            {bookmark.takeaway ? t("bookmarks.takeawayLine", { text: bookmark.takeaway }) : bookmark.excerpt}
          </span>
        )}
        {(bookmark.topics.length > 0 || numbers.length > 0) && (
          <span className="flex flex-wrap items-center gap-1.5 text-caption-1-regular text-text-tertiary">
            {bookmark.topics.map((topic) => (
              <Chip key={topic} variant="caption" color="soft">
                #{topic}
              </Chip>
            ))}
            {numbers.map((name) => {
              const own = platform?.metric_labels[name];
              return (
                <span key={name} className="tabular-nums">
                  {own ? (locale === "en" ? own.en : own.zh) : t(`metrics.field.${name}`)} {formatCount(bookmark.metrics[name], locale)}
                </span>
              );
            })}
          </span>
        )}
      </button>
      <a
        href={bookmark.url}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={t("bookmarks.openSource")}
        className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg text-foreground-icon-secondary outline-none hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
      >
        <RiExternalLinkLine className="size-4" aria-hidden />
      </a>
    </li>
  );
}
