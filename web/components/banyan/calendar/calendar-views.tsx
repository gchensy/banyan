"use client";

import {
  RiAlertFill,
  RiCalendarLine,
  RiFileTextLine,
  RiFlashlightLine,
  RiLightbulbLine,
  RiSendPlaneLine,
} from "@remixicon/react";
import { useState, type DragEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { formatDayHeading, weekdayLabels, type CalendarWindow } from "@/lib/calendar";
import { formatTime, localDayKey } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  platformName,
  type CalendarIdea,
  type CalendarTarget,
  type ContentListItem,
  type Platform,
  type TargetState,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { IDEA_STATUS, ScoreChip } from "../ideas/labels";
import { AppLink, appLink } from "../link";
import { PlatformMark } from "../platform-mark";
import { TARGET_STATE, TargetStateChip } from "../publish/labels";

const DRAG_TARGET = "application/x-banyan-calendar-target";
const DRAG_IDEA = "application/x-banyan-calendar-idea";
const MAX_CELL_ITEMS = 4;

/** Semantic tints for compact calendar event pills so state stays scannable in light & dark mode. */
const PILL_TONE: Record<TargetState, string> = {
  pending: "bg-status-purple-background text-status-purple-text",
  validating: "bg-status-cyan-background text-status-cyan-text",
  filling: "bg-status-cyan-background text-status-cyan-text",
  ready: "bg-status-blue-background text-status-blue-text",
  awaiting_manual: "bg-status-yellow-background text-status-yellow-text",
  submitting: "bg-status-cyan-background text-status-cyan-text",
  unknown: "bg-status-orange-background text-status-orange-text",
  success: "bg-status-lime-background text-status-lime-text",
  failed: "bg-status-rose-background text-status-rose-text",
  cancelled: "bg-background-tertiary-default text-text-tertiary line-through",
};

export interface DayBucket {
  targets: CalendarTarget[];
  ideas: CalendarIdea[];
}

function acceptsDrop(event: DragEvent): boolean {
  return event.dataTransfer.types.includes(DRAG_TARGET) || event.dataTransfer.types.includes(DRAG_IDEA);
}

/** Month calendar grid (Mon–Sun) with drag-and-drop rescheduling and per-day selection. */
export function MonthView({
  window: win,
  todayKey,
  selectedDay,
  byDay,
  platforms,
  onSelectDay,
  onSelectTarget,
  onSelectIdea,
  onDropTarget,
  onDropIdea,
}: {
  window: CalendarWindow;
  todayKey: string;
  selectedDay: string;
  byDay: Map<string, DayBucket>;
  platforms: readonly Platform[];
  onSelectDay: (dayKey: string) => void;
  onSelectTarget: (target: CalendarTarget) => void;
  onSelectIdea: (idea: CalendarIdea) => void;
  onDropTarget: (targetId: string, dayKey: string) => void;
  onDropIdea: (ideaId: string, dayKey: string) => void;
}) {
  const { t, locale } = useI18n();
  const [overDay, setOverDay] = useState<string | null>(null);
  const weekdays = weekdayLabels(locale);

  function handleDrop(event: DragEvent, dayKey: string) {
    event.preventDefault();
    setOverDay(null);
    const targetId = event.dataTransfer.getData(DRAG_TARGET);
    if (targetId) {
      onDropTarget(targetId, dayKey);
      return;
    }
    const ideaId = event.dataTransfer.getData(DRAG_IDEA);
    if (ideaId) onDropIdea(ideaId, dayKey);
  }

  return (
    <div className="overflow-hidden rounded-2xl border border-separator-border bg-background-primary-default shadow-xs dark:bg-background-secondary-default">
      <div className="grid grid-cols-7 border-b border-separator-border bg-background-secondary-default/60">
        {weekdays.map((label, index) => (
          <div
            key={index}
            className="px-2 py-2 text-center text-caption-1-medium text-text-tertiary"
          >
            {label}
          </div>
        ))}
      </div>

      <div className="grid grid-cols-7 divide-x divide-y divide-separator-border">
        {win.days.map((date) => {
          const dayKey = localDayKey(date);
          const inMonth = date.getMonth() === win.focusMonth;
          const isToday = dayKey === todayKey;
          const isSelected = dayKey === selectedDay;
          const bucket = byDay.get(dayKey);
          const targets = bucket?.targets ?? [];
          const ideas = bucket?.ideas ?? [];
          const total = targets.length + ideas.length;
          const visibleTargets = targets.slice(0, MAX_CELL_ITEMS);
          const remainingSlots = Math.max(0, MAX_CELL_ITEMS - visibleTargets.length);
          const visibleIdeas = ideas.slice(0, remainingSlots);
          const overflow = total - visibleTargets.length - visibleIdeas.length;

          return (
            <div
              key={dayKey}
              onClick={() => onSelectDay(dayKey)}
              onDragOver={(event) => {
                if (!acceptsDrop(event)) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = "move";
                setOverDay(dayKey);
              }}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOverDay(null);
              }}
              onDrop={(event) => handleDrop(event, dayKey)}
              className={cx(
                "flex min-h-[84px] cursor-pointer flex-col gap-1 p-1.5 transition-colors sm:min-h-[124px] sm:p-2",
                !inMonth && "bg-background-secondary-default/40",
                isSelected && "bg-accent-500/5 ring-1 ring-inset ring-accent-500",
                overDay === dayKey && "bg-accent-500/10 ring-2 ring-inset ring-accent-500",
              )}
            >
              <div className="flex items-center justify-between gap-1">
                <button
                  type="button"
                  onClick={(event) => {
                    event.stopPropagation();
                    onSelectDay(dayKey);
                  }}
                  aria-label={formatDayHeading(dayKey, locale)}
                  aria-pressed={isSelected}
                  className={cx(
                    "inline-flex size-6 items-center justify-center rounded-full text-caption-1-semibold tabular-nums outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                    isToday
                      ? "bg-accent-500 text-text-white"
                      : inMonth
                        ? "text-text-primary hover:bg-background-secondary-hover"
                        : "text-text-tertiary hover:bg-background-secondary-hover",
                  )}
                >
                  {date.getDate()}
                </button>
                {total > 0 && (
                  <span className="text-caption-1-regular tabular-nums text-text-tertiary sm:hidden">
                    {total}
                  </span>
                )}
              </div>

              <div className="hidden flex-col gap-1 sm:flex">
                {visibleTargets.map((target) => {
                  const platform = platforms.find((p) => p.code === target.platform_code);
                  const pName = platformName(platform, target.platform_code, locale);
                  return (
                    <button
                      key={target.id}
                      type="button"
                      draggable={target.reschedulable}
                      onDragStart={(event) => {
                        if (!target.reschedulable) return;
                        event.dataTransfer.setData(DRAG_TARGET, target.id);
                        event.dataTransfer.effectAllowed = "move";
                      }}
                      onClick={(event) => {
                        event.stopPropagation();
                        onSelectDay(dayKey);
                        onSelectTarget(target);
                      }}
                      title={`${formatTime(target.at, locale)} · ${pName} · ${t(TARGET_STATE[target.state].label)} · ${target.content_title || t("contents.untitled")}`}
                      className={cx(
                        "flex w-full items-center gap-1 rounded-md px-1.5 py-0.5 text-start text-caption-1-medium transition-opacity hover:opacity-90 outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                        PILL_TONE[target.state],
                        target.reschedulable ? "cursor-grab active:cursor-grabbing" : "cursor-pointer",
                      )}
                    >
                      <span className="shrink-0 tabular-nums opacity-80">{formatTime(target.at, locale)}</span>
                      <span className="min-w-0 flex-1 truncate">
                        {target.content_title || t("contents.untitled")}
                      </span>
                      {target.auto_submit && (
                        <RiFlashlightLine
                          className="size-3 shrink-0"
                          aria-hidden
                        />
                      )}
                      {target.waiting_for_review && (
                        <RiAlertFill
                          className="size-3 shrink-0 text-status-yellow-text"
                          aria-hidden
                        />
                      )}
                    </button>
                  );
                })}

                {visibleIdeas.map((idea) => (
                  <button
                    key={idea.id}
                    type="button"
                    draggable
                    onDragStart={(event) => {
                      event.dataTransfer.setData(DRAG_IDEA, idea.id);
                      event.dataTransfer.effectAllowed = "move";
                    }}
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelectDay(dayKey);
                      onSelectIdea(idea);
                    }}
                    title={idea.title}
                    className="flex w-full cursor-grab items-center gap-1 rounded-md border border-dashed border-separator-border bg-background-secondary-default px-1.5 py-0.5 text-start text-caption-1-medium text-text-secondary hover:bg-background-secondary-hover active:cursor-grabbing outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                  >
                    <RiLightbulbLine className="size-3 shrink-0 text-status-purple-text" aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{idea.title}</span>
                  </button>
                ))}

                {overflow > 0 && (
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelectDay(dayKey);
                    }}
                    className="px-1 text-start text-caption-1-medium text-text-tertiary hover:text-text-primary"
                  >
                    {t("calendar.moreCount", { count: overflow })}
                  </button>
                )}
              </div>

              {total > 0 && (
                <div className="mt-auto flex flex-wrap gap-1 sm:hidden" aria-hidden>
                  {targets.slice(0, 4).map((target) => (
                    <span
                      key={target.id}
                      className={cx("size-2 rounded-full", PILL_TONE[target.state])}
                    />
                  ))}
                  {ideas.slice(0, 2).map((idea) => (
                    <span key={idea.id} className="size-2 rounded-full border border-status-purple-text" />
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** 7-day expanded week grid (Mon–Sun) with rich target & idea cards and drag-and-drop rescheduling. */
export function WeekView({
  window: win,
  todayKey,
  byDay,
  platforms,
  onSelectTarget,
  onSelectIdea,
  onDropTarget,
  onDropIdea,
}: {
  window: CalendarWindow;
  todayKey: string;
  byDay: Map<string, DayBucket>;
  platforms: readonly Platform[];
  onSelectTarget: (target: CalendarTarget) => void;
  onSelectIdea: (idea: CalendarIdea) => void;
  onDropTarget: (targetId: string, dayKey: string) => void;
  onDropIdea: (ideaId: string, dayKey: string) => void;
}) {
  const { t, locale } = useI18n();
  const [overDay, setOverDay] = useState<string | null>(null);
  const weekdays = weekdayLabels(locale);

  function handleDrop(event: DragEvent, dayKey: string) {
    event.preventDefault();
    setOverDay(null);
    const targetId = event.dataTransfer.getData(DRAG_TARGET);
    if (targetId) {
      onDropTarget(targetId, dayKey);
      return;
    }
    const ideaId = event.dataTransfer.getData(DRAG_IDEA);
    if (ideaId) onDropIdea(ideaId, dayKey);
  }

  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-7">
      {win.days.map((date, idx) => {
        const dayKey = localDayKey(date);
        const isToday = dayKey === todayKey;
        const bucket = byDay.get(dayKey);
        const targets = bucket?.targets ?? [];
        const ideas = bucket?.ideas ?? [];

        return (
          <section
            key={dayKey}
            aria-label={formatDayHeading(dayKey, locale)}
            onDragOver={(event) => {
              if (!acceptsDrop(event)) return;
              event.preventDefault();
              event.dataTransfer.dropEffect = "move";
              setOverDay(dayKey);
            }}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOverDay(null);
            }}
            onDrop={(event) => handleDrop(event, dayKey)}
            className={cx(
              "flex min-h-[160px] flex-col gap-2 rounded-2xl bg-background-secondary-default p-2.5 transition-shadow md:min-h-[360px]",
              isToday && "ring-1 ring-accent-500",
              overDay === dayKey && "ring-2 ring-accent-500",
            )}
          >
            <header className="flex items-center justify-between gap-1 border-b border-separator-border pb-2">
              <div className="flex items-center gap-1.5">
                <span className="text-caption-1-medium text-text-tertiary">{weekdays[idx]}</span>
                <span
                  className={cx(
                    "inline-flex size-6 items-center justify-center rounded-full text-caption-1-semibold tabular-nums",
                    isToday ? "bg-accent-500 text-text-white" : "text-text-primary",
                  )}
                >
                  {date.getDate()}
                </span>
              </div>
              {targets.length + ideas.length > 0 && (
                <Chip variant="caption" color="soft">
                  {targets.length + ideas.length}
                </Chip>
              )}
            </header>

            <div className="flex flex-col gap-2">
              {targets.map((target) => {
                const platform = platforms.find((p) => p.code === target.platform_code);
                return (
                  <button
                    key={target.id}
                    type="button"
                    draggable={target.reschedulable}
                    onDragStart={(event) => {
                      if (!target.reschedulable) return;
                      event.dataTransfer.setData(DRAG_TARGET, target.id);
                      event.dataTransfer.effectAllowed = "move";
                    }}
                    onClick={() => onSelectTarget(target)}
                    className={cx(
                      "flex flex-col gap-1.5 rounded-xl bg-background-primary-default p-2.5 text-start shadow-2xs transition-colors hover:bg-background-secondary-hover dark:bg-background-tertiary-default outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                      target.reschedulable ? "cursor-grab active:cursor-grabbing" : "cursor-pointer",
                    )}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="flex min-w-0 items-center gap-1.5">
                        <PlatformMark code={target.platform_code} platform={platform} size="sm" />
                        <span className="text-caption-1-semibold tabular-nums text-text-secondary">
                          {formatTime(target.at, locale)}
                        </span>
                      </span>
                      <span className="flex items-center gap-1">
                        {target.auto_submit && (
                          <RiFlashlightLine className="size-3.5 text-status-purple-text" aria-hidden />
                        )}
                        {target.waiting_for_review && (
                          <RiAlertFill className="size-3.5 text-status-yellow-text" aria-hidden />
                        )}
                      </span>
                    </div>
                    <span className="line-clamp-2 text-body-2-medium text-text-primary">
                      {target.content_title || t("contents.untitled")}
                    </span>
                    <span className="truncate text-caption-1-regular text-text-tertiary">
                      {target.account.display_name}
                    </span>
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      <TargetStateChip state={target.state} />
                    </div>
                  </button>
                );
              })}

              {ideas.map((idea) => (
                <button
                  key={idea.id}
                  type="button"
                  draggable
                  onDragStart={(event) => {
                    event.dataTransfer.setData(DRAG_IDEA, idea.id);
                    event.dataTransfer.effectAllowed = "move";
                  }}
                  onClick={() => onSelectIdea(idea)}
                  className="flex cursor-grab flex-col gap-1.5 rounded-xl border border-dashed border-separator-border bg-background-primary-default p-2.5 text-start transition-colors hover:bg-background-secondary-hover active:cursor-grabbing dark:bg-background-tertiary-default outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                >
                  <span className="flex items-center gap-1.5 text-caption-1-medium text-status-purple-text">
                    <RiLightbulbLine className="size-3.5 shrink-0" aria-hidden />
                    {t("calendar.ideaBadge")}
                  </span>
                  <span className="line-clamp-2 text-body-2-medium text-text-primary">{idea.title}</span>
                  <div className="flex flex-wrap items-center gap-1">
                    <Chip variant="caption" color={IDEA_STATUS[idea.status].color}>
                      {t(IDEA_STATUS[idea.status].label)}
                    </Chip>
                    <ScoreChip score={idea.score} />
                  </div>
                </button>
              ))}

              {targets.length === 0 && ideas.length === 0 && (
                <p className="py-4 text-center text-caption-1-regular text-text-tertiary">
                  {t("calendar.dayEmptyShort")}
                </p>
              )}
            </div>
          </section>
        );
      })}
    </div>
  );
}

/** Detailed breakdown rows for one day (shared by MonthView's selected-day panel and ListView). */
function DayItemsList({
  targets,
  ideas,
  platforms,
  contentsByIdea,
  onSelectTarget,
  onRescheduleTarget,
  onSelectIdea,
}: {
  targets: readonly CalendarTarget[];
  ideas: readonly CalendarIdea[];
  platforms: readonly Platform[];
  contentsByIdea: Map<string, ContentListItem[]>;
  onSelectTarget: (target: CalendarTarget) => void;
  onRescheduleTarget: (target: CalendarTarget) => void;
  onSelectIdea: (idea: CalendarIdea) => void;
}) {
  const { t, locale } = useI18n();

  return (
    <div className="flex flex-col gap-2">
      {targets.map((target) => {
        const platform = platforms.find((p) => p.code === target.platform_code);
        const pName = platformName(platform, target.platform_code, locale);
        return (
          <article
            key={target.id}
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-background-primary-default px-3.5 py-2.5 shadow-2xs dark:bg-background-tertiary-default"
          >
            <button
              type="button"
              onClick={() => onSelectTarget(target)}
              className="flex min-w-0 flex-1 items-center gap-3 text-start outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring rounded-lg"
            >
              <span className="w-12 shrink-0 text-body-2-medium tabular-nums text-text-secondary">
                {formatTime(target.at, locale)}
              </span>
              <PlatformMark code={target.platform_code} platform={platform} size="sm" />
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className="truncate text-body-medium text-text-primary">
                    {target.content_title || t("contents.untitled")}
                  </span>
                  <TargetStateChip state={target.state} />
                  {target.auto_submit && (
                    <Chip variant="caption" color="purple" className="gap-1">
                      <RiFlashlightLine className="size-3" aria-hidden />
                      {t("publish.target.autoSubmitBadge")}
                    </Chip>
                  )}
                  {target.waiting_for_review && (
                    <Chip variant="caption" color="yellow" className="gap-1">
                      <RiAlertFill className="size-3" aria-hidden />
                      {t("calendar.waitingForReview")}
                    </Chip>
                  )}
                </span>
                <span className="truncate text-caption-1-regular text-text-tertiary">
                  {[
                    pName,
                    target.account.display_name,
                    target.channel
                      ? target.channel.kind === "manual"
                        ? t("publish.channel.manual")
                        : target.channel.name
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </div>
            </button>

            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              {target.reschedulable && (
                <Button
                  variant="secondary"
                  size="xs"
                  leadingIcon={RiCalendarLine}
                  onClick={() => onRescheduleTarget(target)}
                >
                  {t("publish.target.reschedule")}
                </Button>
              )}
              <ButtonLink
                variant="secondary"
                size="xs"
                leadingIcon={RiSendPlaneLine}
                {...appLink(`/publish/${target.job_id}?target=${target.id}`)}
              >
                {t("calendar.openJobShort")}
              </ButtonLink>
            </div>
          </article>
        );
      })}

      {ideas.map((idea) => {
        const linked = contentsByIdea.get(idea.id) ?? [];
        return (
          <article
            key={idea.id}
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-separator-border bg-background-primary-default px-3.5 py-2.5 dark:bg-background-tertiary-default"
          >
            <button
              type="button"
              onClick={() => onSelectIdea(idea)}
              className="flex min-w-0 flex-1 items-center gap-3 text-start outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring rounded-lg"
            >
              <span className="inline-flex w-12 shrink-0 items-center justify-center text-status-purple-text">
                <RiLightbulbLine className="size-4" aria-hidden />
              </span>
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className="truncate text-body-medium text-text-primary">{idea.title}</span>
                  <Chip variant="caption" color={IDEA_STATUS[idea.status].color}>
                    {t(IDEA_STATUS[idea.status].label)}
                  </Chip>
                  <ScoreChip score={idea.score} />
                </span>
                {idea.topics.length > 0 && (
                  <span className="truncate text-caption-1-regular text-text-tertiary">
                    {idea.topics.map((topic) => `#${topic}`).join(" ")}
                  </span>
                )}
              </div>
            </button>

            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              {linked.slice(0, 1).map((content) => (
                <ButtonLink
                  key={content.id}
                  variant="secondary"
                  size="xs"
                  leadingIcon={RiFileTextLine}
                  {...appLink(`/contents/${content.id}`)}
                >
                  {t("calendar.openLinkedContent")}
                </ButtonLink>
              ))}
              <AppLink
                href="/ideas"
                className="text-caption-1-medium text-text-secondary underline underline-offset-2 hover:text-text-primary"
              >
                {t("nav.ideas")}
              </AppLink>
            </div>
          </article>
        );
      })}
    </div>
  );
}

/** Selected day breakdown rendered below MonthView so mobile & busy days stay readable. */
export function SelectedDayPanel({
  dayKey,
  todayKey,
  bucket,
  platforms,
  contentsByIdea,
  onSelectTarget,
  onRescheduleTarget,
  onSelectIdea,
}: {
  dayKey: string;
  todayKey: string;
  bucket: DayBucket | undefined;
  platforms: readonly Platform[];
  contentsByIdea: Map<string, ContentListItem[]>;
  onSelectTarget: (target: CalendarTarget) => void;
  onRescheduleTarget: (target: CalendarTarget) => void;
  onSelectIdea: (idea: CalendarIdea) => void;
}) {
  const { t, locale } = useI18n();
  const targets = bucket?.targets ?? [];
  const ideas = bucket?.ideas ?? [];
  const total = targets.length + ideas.length;

  return (
    <section
      aria-label={formatDayHeading(dayKey, locale)}
      className="flex flex-col gap-3 rounded-2xl bg-background-secondary-default p-4"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-headline-medium text-text-primary">
          <span>{formatDayHeading(dayKey, locale)}</span>
          {dayKey === todayKey && (
            <Chip variant="caption" color="blue">
              {t("calendar.today")}
            </Chip>
          )}
        </h2>
        <span className="text-caption-1-medium text-text-tertiary">
          {t("calendar.dayCount", { count: total })}
        </span>
      </header>
      {total === 0 ? (
        <p className="text-body-2-regular text-text-tertiary">{t("calendar.dayEmpty")}</p>
      ) : (
        <DayItemsList
          targets={targets}
          ideas={ideas}
          platforms={platforms}
          contentsByIdea={contentsByIdea}
          onSelectTarget={onSelectTarget}
          onRescheduleTarget={onRescheduleTarget}
          onSelectIdea={onSelectIdea}
        />
      )}
    </section>
  );
}

/** Chronological day-by-day agenda list for the active calendar range. */
export function AgendaListView({
  todayKey,
  byDay,
  platforms,
  contentsByIdea,
  onSelectTarget,
  onRescheduleTarget,
  onSelectIdea,
}: {
  todayKey: string;
  byDay: Map<string, DayBucket>;
  platforms: readonly Platform[];
  contentsByIdea: Map<string, ContentListItem[]>;
  onSelectTarget: (target: CalendarTarget) => void;
  onRescheduleTarget: (target: CalendarTarget) => void;
  onSelectIdea: (idea: CalendarIdea) => void;
}) {
  const { t, locale } = useI18n();
  const dayKeys = [...byDay.keys()].sort();

  return (
    <div className="flex flex-col gap-4">
      {dayKeys.map((dayKey) => {
        const bucket = byDay.get(dayKey);
        if (!bucket || (bucket.targets.length === 0 && bucket.ideas.length === 0)) return null;
        return (
          <section
            key={dayKey}
            aria-label={formatDayHeading(dayKey, locale)}
            className="flex flex-col gap-2.5 rounded-2xl bg-background-secondary-default p-4"
          >
            <header className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-body-medium text-text-primary">
                <span>{formatDayHeading(dayKey, locale)}</span>
                {dayKey === todayKey && (
                  <Chip variant="caption" color="blue">
                    {t("calendar.today")}
                  </Chip>
                )}
              </h2>
              <span className="text-caption-1-medium text-text-tertiary">
                {t("calendar.dayCount", { count: bucket.targets.length + bucket.ideas.length })}
              </span>
            </header>
            <DayItemsList
              targets={bucket.targets}
              ideas={bucket.ideas}
              platforms={platforms}
              contentsByIdea={contentsByIdea}
              onSelectTarget={onSelectTarget}
              onRescheduleTarget={onRescheduleTarget}
              onSelectIdea={onSelectIdea}
            />
          </section>
        );
      })}
    </div>
  );
}
