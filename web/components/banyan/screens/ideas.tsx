"use client";

import {
  RiAddLine,
  RiArrowRightLine,
  RiCalendarLine,
  RiExternalLinkLine,
  RiFileAddLine,
  RiFileTextLine,
  RiLightbulbLine,
  RiMagicLine,
  RiMore2Fill,
  RiPencilLine,
  RiSearchLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type DragEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Dropdown, DropdownDivider, DropdownItem, DropdownPopover, DropdownTrigger } from "@/components/base/dropdown/dropdown";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { formatDay } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  IDEA_STATUSES,
  keys,
  useIdeaContents,
  useIdeas,
  usePlatforms,
  type ContentListItem,
  type Idea,
  type IdeaFilter,
  type IdeaStatus,
} from "@/lib/queries";
import { useDebounced } from "@/lib/use-debounced";
import { cx } from "@/utils/cx";

import { CreateContent } from "../contents/create-content";
import { ContentStatusChip } from "../contents/labels";
import { IdeaForm } from "../ideas/idea-form";
import { IDEA_STATUS, ScoreChip } from "../ideas/labels";
import { TopicSuggestionsModal } from "../ideas/topic-suggestions-modal";
import { AppLink } from "../link";
import { PageHeader } from "../page";
import { useNotice } from "../ui/notice";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const BOARD: readonly IdeaStatus[] = IDEA_STATUSES.filter((s) => s !== "dropped");
const DRAG_TYPE = "application/x-banyan-idea";

/**
 * `/ideas`: the idea board (docs/07 §7, docs/10 §4): inbox → researching → scheduled → writing →
 * done, plus dropped on request. Cards move by dragging or from their menu (any move is allowed);
 * the move shows at once and is put back if the server refuses it.
 */
export function IdeasScreen() {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const platforms = usePlatforms();
  const [q, setQ] = useState("");
  const [topic, setTopic] = useState("");
  const [showDropped, setShowDropped] = useState(false);
  const [editing, setEditing] = useState<{ idea: Idea | null; status: IdeaStatus } | null>(null);
  const [converting, setConverting] = useState<Idea | null>(null);
  const [suggestOpen, setSuggestOpen] = useState(false);
  const [over, setOver] = useState<IdeaStatus | null>(null);
  const filter: IdeaFilter = { status: null, q: useDebounced(q.trim()), topic: useDebounced(topic.trim().replace(/^#+/, "")) };
  const ideas = useIdeas(filter);
  const contents = useIdeaContents();
  const columns = showDropped ? IDEA_STATUSES : BOARD;

  const byIdea = useMemo(() => {
    const map = new Map<string, ContentListItem[]>();
    for (const content of contents.data ?? []) {
      if (content.idea_id) map.set(content.idea_id, [...(map.get(content.idea_id) ?? []), content]);
    }
    return map;
  }, [contents.data]);

  async function move(idea: Idea, status: IdeaStatus) {
    if (idea.status === status) return;
    const key = keys.ideas(filter);
    const before = client.getQueryData<Idea[]>(key);
    client.setQueryData<Idea[]>(key, (list) => list?.map((x) => (x.id === idea.id ? { ...x, status } : x)));
    try {
      await api(`/ideas/${idea.id}`, { method: "PATCH", body: { status } });
      notify(t("ideas.moved", { status: t(IDEA_STATUS[status].label) }));
    } catch (error) {
      client.setQueryData(key, before);
      notify(errorMessage(error, t), "info");
    } finally {
      void client.invalidateQueries({ queryKey: keys.ideasAll });
      void client.invalidateQueries({ queryKey: keys.calendarAll });
    }
  }

  function onDrop(event: DragEvent, status: IdeaStatus) {
    event.preventDefault();
    setOver(null);
    const id = event.dataTransfer.getData(DRAG_TYPE);
    const idea = ideas.data?.find((x) => x.id === id);
    if (idea) void move(idea, status);
  }

  const total = ideas.data?.length ?? 0;
  const filtered = Boolean(filter.q || filter.topic);

  return (
    <>
      <PageHeader
        title={t("ideas.title")}
        subtitle={t("ideas.subtitle")}
        actions={
          <>
            <Button size="small" variant="secondary" leadingIcon={RiMagicLine} onClick={() => setSuggestOpen(true)}>
              {t("topicSuggestions.trigger")}
            </Button>
            <Button size="small" leadingIcon={RiAddLine} onClick={() => setEditing({ idea: null, status: "inbox" })}>
              {t("ideas.add")}
            </Button>
          </>
        }
      />
      <section aria-label={t("materials.filters")} className="flex flex-wrap items-center gap-3 px-1">
        <Input
          aria-label={t("ideas.search")}
          placeholder={t("ideas.search")}
          leadingIcon={RiSearchLine}
          value={q}
          onChange={setQ}
          type="search"
          size="small"
          className="min-w-[220px] flex-1"
        />
        <Input
          aria-label={t("ideas.topicFilter")}
          placeholder={t("ideas.topicFilter")}
          value={topic}
          onChange={setTopic}
          size="small"
          className="w-48"
        />
        <Checkbox isSelected={showDropped} onChange={setShowDropped}>
          {t("ideas.showDropped")}
        </Checkbox>
      </section>

      {ideas.isPending ? (
        <div className="grid grid-cols-5 gap-3">
          {BOARD.map((s) => (
            <Skeleton key={s} className="h-[320px]" />
          ))}
        </div>
      ) : ideas.isError ? (
        <ErrorState error={ideas.error} onRetry={() => void ideas.refetch()} />
      ) : total === 0 && !filtered ? (
        <EmptyState
          icon={RiLightbulbLine}
          title={t("ideas.emptyTitle")}
          body={t("ideas.emptyBody")}
          action={
            <Button size="small" leadingIcon={RiAddLine} onClick={() => setEditing({ idea: null, status: "inbox" })}>
              {t("ideas.addFirst")}
            </Button>
          }
        />
      ) : (
        <div
          className={cx(
            "grid auto-cols-[minmax(200px,1fr)] grid-flow-col gap-3 overflow-x-auto pb-2",
            ideas.isPlaceholderData && "opacity-60 transition-opacity",
          )}
        >
          {columns.map((status) => {
            const cards = (ideas.data ?? []).filter((idea) => idea.status === status);
            return (
              <section
                key={status}
                aria-label={t(IDEA_STATUS[status].label)}
                onDragOver={(event) => {
                  if (!event.dataTransfer.types.includes(DRAG_TYPE)) return;
                  event.preventDefault();
                  event.dataTransfer.dropEffect = "move";
                  setOver(status);
                }}
                onDragLeave={(event) => {
                  if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(null);
                }}
                onDrop={(event) => onDrop(event, status)}
                className={cx(
                  "flex min-h-[320px] flex-col gap-2 rounded-2xl bg-background-secondary-default p-3 transition-shadow",
                  over === status && "ring-2 ring-accent-500",
                )}
              >
                <header className="flex items-center justify-between gap-2 px-1">
                  <h2 className="flex items-center gap-2 text-body-medium text-text-primary">
                    {t(IDEA_STATUS[status].label)}
                    <Chip variant="caption" color="soft">
                      {cards.length}
                    </Chip>
                  </h2>
                  {status !== "dropped" && (
                    <button
                      type="button"
                      aria-label={t("ideas.addTo", { status: t(IDEA_STATUS[status].label) })}
                      onClick={() => setEditing({ idea: null, status })}
                      className="inline-flex size-7 items-center justify-center rounded-lg text-foreground-icon-secondary outline-none hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                    >
                      <RiAddLine className="size-4" aria-hidden />
                    </button>
                  )}
                </header>
                <ul className="flex flex-col gap-2">
                  {cards.map((idea) => (
                    <IdeaCard
                      key={idea.id}
                      idea={idea}
                      contents={byIdea.get(idea.id) ?? []}
                      onEdit={() => setEditing({ idea, status: idea.status })}
                      onMove={(next) => void move(idea, next)}
                      onToContent={() => setConverting(idea)}
                    />
                  ))}
                </ul>
                {cards.length === 0 && (
                  <p className="px-1 py-6 text-center text-caption-1-regular text-text-tertiary">
                    {filtered ? t("ideas.noMatch") : t("ideas.dropHere")}
                  </p>
                )}
              </section>
            );
          })}
        </div>
      )}

      {editing && (
        <IdeaForm
          key={editing.idea?.id ?? `new-${editing.status}`}
          idea={editing.idea}
          status={editing.status}
          onClose={() => setEditing(null)}
          onToContent={(idea) => {
            setEditing(null);
            setConverting(idea);
          }}
        />
      )}
      {converting && platforms.data && (
        <CreateContent platforms={platforms.data} idea={converting} onClose={() => setConverting(null)} />
      )}
      {suggestOpen && <TopicSuggestionsModal isOpen onClose={() => setSuggestOpen(false)} />}
    </>
  );
}

function IdeaCard({
  idea,
  contents,
  onEdit,
  onMove,
  onToContent,
}: {
  idea: Idea;
  contents: ContentListItem[];
  onEdit: () => void;
  onMove: (status: IdeaStatus) => void;
  onToContent: () => void;
}) {
  const { t, locale } = useI18n();
  const [menuOpen, setMenuOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  return (
    <li
      draggable
      onDragStart={(event) => {
        event.dataTransfer.setData(DRAG_TYPE, idea.id);
        event.dataTransfer.effectAllowed = "move";
        setDragging(true);
      }}
      onDragEnd={() => setDragging(false)}
      className={cx(
        "flex cursor-grab flex-col gap-2 rounded-xl bg-background-primary-default p-3 shadow-xs active:cursor-grabbing dark:bg-background-tertiary-default",
        dragging && "opacity-50",
      )}
    >
      <div className="flex items-start gap-2">
        <button
          type="button"
          onClick={onEdit}
          className="min-w-0 flex-1 text-start text-body-2-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
        >
          {idea.title}
        </button>
        <ScoreChip score={idea.score} />
        <Dropdown isOpen={menuOpen} onOpenChange={setMenuOpen}>
          <DropdownTrigger
            aria-label={t("ideas.actions", { title: idea.title })}
            className="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-foreground-icon-secondary hover:bg-background-secondary-hover"
          >
            <RiMore2Fill className="size-4" aria-hidden />
          </DropdownTrigger>
          <DropdownPopover aria-label={t("ideas.actions", { title: idea.title })} placement="bottom end">
            <DropdownItem
              onSelect={() => {
                setMenuOpen(false);
                onEdit();
              }}
            >
              <RiPencilLine className="size-5 text-foreground-icon-secondary" aria-hidden />
              {t("ideas.edit")}
            </DropdownItem>
            <DropdownItem
              onSelect={() => {
                setMenuOpen(false);
                onToContent();
              }}
            >
              <RiFileAddLine className="size-5 text-foreground-icon-secondary" aria-hidden />
              {t("ideas.toContent.button")}
            </DropdownItem>
            <DropdownDivider />
            {IDEA_STATUSES.filter((s) => s !== idea.status).map((status) => (
              <DropdownItem
                key={status}
                onSelect={() => {
                  setMenuOpen(false);
                  onMove(status);
                }}
              >
                <RiArrowRightLine className="size-5 text-foreground-icon-secondary" aria-hidden />
                {t("ideas.moveTo", { status: t(IDEA_STATUS[status].label) })}
              </DropdownItem>
            ))}
          </DropdownPopover>
        </Dropdown>
      </div>
      {idea.note && <p className="line-clamp-3 text-caption-1-regular text-text-secondary">{idea.note}</p>}
      {(idea.topics.length > 0 || idea.scheduled_for || idea.source_url) && (
        <div className="flex flex-wrap items-center gap-1.5 text-caption-1-regular text-text-tertiary">
          {idea.topics.map((topic) => (
            <Chip key={topic} variant="caption" color="soft">
              #{topic}
            </Chip>
          ))}
          {idea.scheduled_for && (
            <span className="inline-flex items-center gap-1">
              <RiCalendarLine className="size-3.5" aria-hidden />
              {formatDay(idea.scheduled_for, locale)}
            </span>
          )}
          {idea.source_url && (
            <a
              href={idea.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 hover:text-text-primary"
            >
              <RiExternalLinkLine className="size-3.5" aria-hidden />
              {t("ideas.source")}
            </a>
          )}
        </div>
      )}
      {contents.length > 0 && (
        <ul className="flex flex-col gap-1 border-t border-separator-border pt-2">
          {contents.map((content) => (
            <li key={content.id}>
              <AppLink
                href={`/contents/${content.id}`}
                className="flex items-center gap-1.5 rounded-md text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              >
                <RiFileTextLine className="size-3.5 shrink-0" aria-hidden />
                <span className="min-w-0 flex-1 truncate">{content.title || t("contents.untitled")}</span>
                <ContentStatusChip status={content.status} />
              </AppLink>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}
