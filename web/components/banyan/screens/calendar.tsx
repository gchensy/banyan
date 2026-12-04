"use client";

import {
  RiArrowLeftSLine,
  RiArrowRightSLine,
  RiCalendarLine,
  RiFileList3Line,
  RiFilterOffLine,
  RiLightbulbLine,
  RiSendPlaneLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { api, errorMessage } from "@/lib/api";
import {
  defaultSelectedDay,
  formatPeriodTitle,
  getCalendarWindow,
  shiftAnchor,
  startOfDay,
  type CalendarView,
} from "@/lib/calendar";
import {
  combineDayWithTimeFromIso,
  isFutureIso,
  isoToLocalDayKey,
  localDayKey,
  localTimeZone,
  localTimeZoneLabel,
} from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  useAccounts,
  useCalendar,
  useIdeaContents,
  usePlatforms,
  type CalendarFilter,
  type CalendarIdea,
  type CalendarTarget,
  type ContentListItem,
  type TargetState,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { CreateContent } from "../contents/create-content";
import { IdeaDetailDrawer, TargetDetailDrawer } from "../calendar/calendar-drawers";
import { AgendaListView, MonthView, SelectedDayPanel, WeekView, type DayBucket } from "../calendar/calendar-views";
import { appLink } from "../link";
import { PageHeader } from "../page";
import { STATE_ORDER, TARGET_STATE } from "../publish/labels";
import { RescheduleTargetModal } from "../publish/reschedule-modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const ALL = "all";

/**
 * `/calendar`: scheduled & published publish targets plus scheduled ideas across a month, week,
 * or chronological list (docs/05 §6, docs/09 §2, docs/10 §3).
 */
export function CalendarScreen() {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [view, setView] = useState<CalendarView>("month");
  const [anchor, setAnchor] = useState<Date>(() => startOfDay(new Date()));
  const [pickedDay, setPickedDay] = useState<string | null>(null);
  const [platform, setPlatform] = useState<string | null>(null);
  const [accountId, setAccountId] = useState<string | null>(null);
  const [state, setState] = useState<TargetState | null>(null);
  const [includeCancelled, setIncludeCancelled] = useState(false);
  const [includeIdeas, setIncludeIdeas] = useState(true);
  const [selectedTargetId, setSelectedTargetId] = useState<string | null>(null);
  const [selectedIdeaId, setSelectedIdeaId] = useState<string | null>(null);
  const [rescheduleState, setRescheduleState] = useState<{
    target: CalendarTarget;
    initialDayKey?: string | null;
  } | null>(null);
  const [convertingIdea, setConvertingIdea] = useState<CalendarIdea | null>(null);

  const todayKey = localDayKey(new Date());
  const tzName = useMemo(() => localTimeZone(), []);
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);
  const win = useMemo(() => getCalendarWindow(view, anchor), [view, anchor]);

  const effectiveSelectedDay = useMemo(() => {
    if (pickedDay && win.days.some((d) => localDayKey(d) === pickedDay)) return pickedDay;
    return defaultSelectedDay(win, todayKey);
  }, [pickedDay, win, todayKey]);

  const platforms = usePlatforms();
  const accounts = useAccounts();
  const ideaContents = useIdeaContents();

  const filter: CalendarFilter = {
    start: win.startIso,
    end: win.endIso,
    platform,
    account_id: accountId,
    state,
    include_cancelled: includeCancelled,
    include_ideas: includeIdeas,
  };
  const calendar = useCalendar(filter);

  const accountOptions = useMemo(() => {
    const list = (accounts.data ?? []).filter((a) => !platform || a.platform_code === platform);
    return [
      { id: ALL, label: t("calendar.filters.allAccounts") },
      ...list.map((a) => ({
        id: a.id,
        label: platform
          ? a.display_name
          : `${platformName(platforms.data?.find((p) => p.code === a.platform_code), a.platform_code, locale)} · ${a.display_name}`,
      })),
    ];
  }, [accounts.data, platform, platforms.data, locale, t]);

  const byDay = useMemo(() => {
    const map = new Map<string, DayBucket>();
    const ensure = (key: string) => {
      let bucket = map.get(key);
      if (!bucket) {
        bucket = { targets: [], ideas: [] };
        map.set(key, bucket);
      }
      return bucket;
    };
    for (const target of calendar.data?.targets ?? []) {
      ensure(isoToLocalDayKey(target.at)).targets.push(target);
    }
    for (const idea of calendar.data?.ideas ?? []) {
      ensure(idea.scheduled_for).ideas.push(idea);
    }
    return map;
  }, [calendar.data]);

  const contentsByIdea = useMemo(() => {
    const map = new Map<string, ContentListItem[]>();
    for (const content of ideaContents.data ?? []) {
      if (content.idea_id) {
        const list = map.get(content.idea_id) ?? [];
        list.push(content);
        map.set(content.idea_id, list);
      }
    }
    return map;
  }, [ideaContents.data]);

  const targets = calendar.data?.targets ?? [];
  const ideas = calendar.data?.ideas ?? [];
  const totalItems = targets.length + ideas.length;
  const scheduledCount = targets.filter((item) => item.state !== "success" && item.state !== "cancelled").length;
  const publishedCount = targets.filter((item) => item.state === "success").length;
  const reviewCount = targets.filter((item) => item.waiting_for_review).length;

  const selectedTarget = selectedTargetId
    ? targets.find((item) => item.id === selectedTargetId) ?? null
    : null;
  const selectedIdea = selectedIdeaId
    ? ideas.find((item) => item.id === selectedIdeaId) ?? null
    : null;

  const hasFilters = Boolean(platform || accountId || state || includeCancelled || !includeIdeas);
  const serverTimezone = calendar.data?.timezone;
  const timezoneDiffers = Boolean(serverTimezone && serverTimezone !== tzName);
  const periodTitle = formatPeriodTitle(view, anchor, win.days, locale);

  function clearFilters() {
    setPlatform(null);
    setAccountId(null);
    setState(null);
    setIncludeCancelled(false);
    setIncludeIdeas(true);
  }

  async function handleDropTarget(targetId: string, dayKey: string) {
    const target = targets.find((item) => item.id === targetId);
    if (!target || !target.reschedulable) return;
    if (isoToLocalDayKey(target.at) === dayKey) return;

    const nextIso = combineDayWithTimeFromIso(dayKey, target.scheduled_at ?? target.at);
    if (dayKey < todayKey) {
      notify(t("errors.SCHEDULE_IN_PAST"), "info");
      return;
    }
    if (!isFutureIso(nextIso)) {
      // Dropped onto today after the original clock time passed: let the person choose a future time.
      setRescheduleState({ target, initialDayKey: dayKey });
      return;
    }

    try {
      await api(`/publish-targets/${encodeURIComponent(target.id)}`, {
        method: "PATCH",
        body: { scheduled_at: nextIso },
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.calendarAll }),
        client.invalidateQueries({ queryKey: keys.jobsAll }),
        client.invalidateQueries({ queryKey: keys.job(target.job_id) }),
        client.invalidateQueries({ queryKey: keys.analyticsAll }),
      ]);
      setPickedDay(dayKey);
      notify(t("publish.schedule.saved"));
    } catch (err) {
      notify(errorMessage(err, t), "info");
    }
  }

  async function handleDropIdea(ideaId: string, dayKey: string) {
    const idea = ideas.find((item) => item.id === ideaId);
    if (!idea || idea.scheduled_for === dayKey) return;
    try {
      await api(`/ideas/${encodeURIComponent(idea.id)}`, {
        method: "PATCH",
        body: { scheduled_for: dayKey },
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.calendarAll }),
        client.invalidateQueries({ queryKey: keys.ideasAll }),
      ]);
      setPickedDay(dayKey);
      notify(t("calendar.ideaRescheduled"));
    } catch (err) {
      notify(errorMessage(err, t), "info");
    }
  }

  return (
    <>
      <PageHeader
        title={t("calendar.title")}
        subtitle={
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span>{t("calendar.subtitle")}</span>
            <span className="text-caption-1-regular text-text-tertiary">
              {t("calendar.timezoneNote", { tz: tzLabel })}
            </span>
            {timezoneDiffers && serverTimezone && (
              <span className="text-caption-1-regular text-text-tertiary">
                {t("calendar.serverTimezoneNote", { serverTz: serverTimezone })}
              </span>
            )}
          </span>
        }
        actions={
          <>
            <ButtonLink variant="secondary" size="small" leadingIcon={RiSendPlaneLine} {...appLink("/publish")}>
              {t("nav.publish")}
            </ButtonLink>
            <ButtonLink variant="secondary" size="small" leadingIcon={RiFileList3Line} {...appLink("/contents")}>
              {t("nav.contents")}
            </ButtonLink>
          </>
        }
      />

      <section
        aria-label={t("calendar.navigationAria")}
        className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-background-secondary-default px-4 py-3"
      >
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1">
            <Button
              variant="secondary"
              size="small"
              iconOnly
              leadingIcon={RiArrowLeftSLine}
              aria-label={t(view === "week" ? "calendar.prevWeek" : "calendar.prevMonth")}
              onClick={() => setAnchor((current) => shiftAnchor(view, current, -1))}
            />
            <Button
              variant="secondary"
              size="small"
              onClick={() => {
                const today = startOfDay(new Date());
                setAnchor(today);
                setPickedDay(localDayKey(today));
              }}
            >
              {t("calendar.today")}
            </Button>
            <Button
              variant="secondary"
              size="small"
              iconOnly
              leadingIcon={RiArrowRightSLine}
              aria-label={t(view === "week" ? "calendar.nextWeek" : "calendar.nextMonth")}
              onClick={() => setAnchor((current) => shiftAnchor(view, current, 1))}
            />
          </div>
          <h2 className="ps-1 text-headline-semibold text-text-primary">{periodTitle}</h2>
        </div>

        <SegmentedControl
          aria-label={t("calendar.viewAria")}
          selectedKeys={[view]}
          onSelectionChange={(selected) => {
            const [key] = [...selected];
            if (key === "month" || key === "week" || key === "list") setView(key);
          }}
        >
          <SegmentedControlItem id="month">{t("calendar.views.month")}</SegmentedControlItem>
          <SegmentedControlItem id="week">{t("calendar.views.week")}</SegmentedControlItem>
          <SegmentedControlItem id="list">{t("calendar.views.list")}</SegmentedControlItem>
        </SegmentedControl>
      </section>

      <section aria-label={t("materials.filters")} className="flex flex-wrap items-center gap-3 px-1">
        <SelectField
          size="sm"
          className="w-40"
          aria-label={t("calendar.filters.platform")}
          value={platform ?? ALL}
          onChange={(value) => {
            const nextPlatform = value === ALL ? null : value;
            setPlatform(nextPlatform);
            if (nextPlatform && accountId) {
              const currentAccount = accounts.data?.find((a) => a.id === accountId);
              if (currentAccount && currentAccount.platform_code !== nextPlatform) setAccountId(null);
            }
          }}
          options={[
            { id: ALL, label: t("contents.allPlatforms") },
            ...(platforms.data ?? []).map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
          ]}
        />
        <SelectField
          size="sm"
          className="w-48"
          aria-label={t("calendar.filters.account")}
          value={accountId ?? ALL}
          onChange={(value) => setAccountId(value === ALL ? null : value)}
          options={accountOptions}
        />
        <SelectField
          size="sm"
          className="w-44"
          aria-label={t("calendar.filters.state")}
          value={state ?? ALL}
          onChange={(value) => setState(value === ALL ? null : (value as TargetState))}
          options={[
            { id: ALL, label: t("publish.allStatuses") },
            ...STATE_ORDER.map((id) => ({ id, label: t(TARGET_STATE[id].label) })),
          ]}
        />
        <Checkbox
          isSelected={state === "cancelled" ? true : includeCancelled}
          isDisabled={state === "cancelled"}
          onChange={setIncludeCancelled}
        >
          {t("calendar.filters.includeCancelled")}
        </Checkbox>
        <Checkbox isSelected={includeIdeas} onChange={setIncludeIdeas}>
          {t("calendar.filters.includeIdeas")}
        </Checkbox>
        {hasFilters && (
          <Button variant="ghost" size="small" leadingIcon={RiFilterOffLine} onClick={clearFilters}>
            {t("materials.clearFilters")}
          </Button>
        )}
      </section>

      {calendar.data && (
        <div className="flex flex-wrap items-center gap-2 px-1" aria-live="polite">
          <Chip variant="caption" color="purple">
            {t("calendar.summary.scheduled", { count: scheduledCount })}
          </Chip>
          <Chip variant="caption" color="lime">
            {t("calendar.summary.published", { count: publishedCount })}
          </Chip>
          {reviewCount > 0 && (
            <Chip variant="caption" color="yellow">
              {t("calendar.summary.waitingReview", { count: reviewCount })}
            </Chip>
          )}
          {includeIdeas && (
            <Chip variant="caption" color="soft">
              {t("calendar.summary.ideas", { count: ideas.length })}
            </Chip>
          )}
          {view !== "list" && (
            <span className="ms-auto hidden text-caption-1-regular text-text-tertiary sm:inline">
              {t("calendar.dragHint")}
            </span>
          )}
        </div>
      )}

      {calendar.isPending ? (
        <Skeleton className="h-[460px]" />
      ) : calendar.isError ? (
        <ErrorState error={calendar.error} onRetry={() => void calendar.refetch()} />
      ) : view === "list" && totalItems === 0 ? (
        hasFilters ? (
          <EmptyState
            icon={RiFilterOffLine}
            title={t("calendar.noMatchTitle")}
            action={
              <Button variant="secondary" size="small" onClick={clearFilters}>
                {t("materials.clearFilters")}
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={RiCalendarLine}
            title={t("calendar.emptyTitle")}
            body={t("calendar.emptyBody")}
            action={
              <div className="flex flex-wrap justify-center gap-2">
                <ButtonLink size="small" leadingIcon={RiFileList3Line} {...appLink("/contents")}>
                  {t("publish.toContents")}
                </ButtonLink>
                <ButtonLink variant="secondary" size="small" leadingIcon={RiLightbulbLine} {...appLink("/ideas")}>
                  {t("nav.ideas")}
                </ButtonLink>
              </div>
            }
          />
        )
      ) : (
        <div className={cx("flex flex-col gap-4", calendar.isPlaceholderData && "opacity-60 transition-opacity")}>
          {view === "month" && (
            <>
              <MonthView
                window={win}
                todayKey={todayKey}
                selectedDay={effectiveSelectedDay}
                byDay={byDay}
                platforms={platforms.data ?? []}
                onSelectDay={setPickedDay}
                onSelectTarget={(item) => setSelectedTargetId(item.id)}
                onSelectIdea={(item) => setSelectedIdeaId(item.id)}
                onDropTarget={(id, day) => void handleDropTarget(id, day)}
                onDropIdea={(id, day) => void handleDropIdea(id, day)}
              />
              <SelectedDayPanel
                dayKey={effectiveSelectedDay}
                todayKey={todayKey}
                bucket={byDay.get(effectiveSelectedDay)}
                platforms={platforms.data ?? []}
                contentsByIdea={contentsByIdea}
                onSelectTarget={(item) => setSelectedTargetId(item.id)}
                onRescheduleTarget={(item) => setRescheduleState({ target: item })}
                onSelectIdea={(item) => setSelectedIdeaId(item.id)}
              />
            </>
          )}

          {view === "week" && (
            <WeekView
              window={win}
              todayKey={todayKey}
              byDay={byDay}
              platforms={platforms.data ?? []}
              onSelectTarget={(item) => setSelectedTargetId(item.id)}
              onSelectIdea={(item) => setSelectedIdeaId(item.id)}
              onDropTarget={(id, day) => void handleDropTarget(id, day)}
              onDropIdea={(id, day) => void handleDropIdea(id, day)}
            />
          )}

          {view === "list" && (
            <AgendaListView
              todayKey={todayKey}
              byDay={byDay}
              platforms={platforms.data ?? []}
              contentsByIdea={contentsByIdea}
              onSelectTarget={(item) => setSelectedTargetId(item.id)}
              onRescheduleTarget={(item) => setRescheduleState({ target: item })}
              onSelectIdea={(item) => setSelectedIdeaId(item.id)}
            />
          )}
        </div>
      )}

      {selectedTarget && (
        <TargetDetailDrawer
          target={selectedTarget}
          platform={platforms.data?.find((p) => p.code === selectedTarget.platform_code)}
          onClose={() => setSelectedTargetId(null)}
          onReschedule={(target) => {
            setSelectedTargetId(null);
            setRescheduleState({ target });
          }}
        />
      )}

      {selectedIdea && (
        <IdeaDetailDrawer
          key={selectedIdea.id}
          idea={selectedIdea}
          linkedContents={contentsByIdea.get(selectedIdea.id) ?? []}
          onClose={() => setSelectedIdeaId(null)}
          onConvertToContent={(idea) => {
            setSelectedIdeaId(null);
            setConvertingIdea(idea);
          }}
        />
      )}

      {rescheduleState && (
        <RescheduleTargetModal
          target={rescheduleState.target}
          platform={platforms.data?.find((p) => p.code === rescheduleState.target.platform_code)}
          waitingForReview={rescheduleState.target.waiting_for_review}
          initialDayKey={rescheduleState.initialDayKey}
          onClose={() => setRescheduleState(null)}
        />
      )}

      {convertingIdea && (
        <CreateContent
          platforms={platforms.data ?? []}
          idea={convertingIdea}
          onClose={() => setConvertingIdea(null)}
        />
      )}
    </>
  );
}
