"use client";

import { RiCalendarLine, RiFlashlightLine, RiTimeLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import { api, errorMessage } from "@/lib/api";
import {
  combineDayWithTimeFromIso,
  fromLocalInput,
  isFutureIso,
  localTimeZoneLabel,
  toLocalInput,
} from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { canAutoSubmit } from "@/lib/publish";
import { keys, platformName, type Job, type Platform, type Target, type TargetState } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";

/** Minimal target fields shared by `TargetOut` and `CalendarTargetOut`. */
export interface SchedulableTarget {
  id: string;
  job_id: string;
  platform_code: string;
  risk_level: "low" | "medium" | "high";
  channel: { id: string; kind: string; name: string; health_status: string } | null;
  state: TargetState;
  scheduled_at: string | null;
  auto_submit: boolean;
}

type ScheduleMode = "schedule" | "now";

function defaultFutureInput(): string {
  return toLocalInput(new Date(Date.now() + 60 * 60_000));
}

function initialWhenValue(scheduledAt: string | null, initialDayKey?: string | null): string {
  if (initialDayKey) {
    const combined = combineDayWithTimeFromIso(initialDayKey, scheduledAt);
    if (isFutureIso(combined)) return toLocalInput(new Date(combined));
    return defaultFutureInput();
  }
  if (scheduledAt && isFutureIso(scheduledAt)) return toLocalInput(new Date(scheduledAt));
  return defaultFutureInput();
}

function sameInstant(a: string | null, b: string | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return new Date(a).getTime() === new Date(b).getTime();
}

/**
 * Reschedule a single pending target (or unschedule it to prepare immediately) and optionally toggle
 * `auto_submit` on low-risk submitting channels (docs/05 §6, `PATCH /api/v1/publish-targets/{id}`).
 */
export function RescheduleTargetModal({
  target,
  platform,
  waitingForReview,
  initialDayKey,
  onClose,
  onSaved,
}: {
  target: SchedulableTarget;
  platform: Platform | undefined;
  waitingForReview: boolean;
  initialDayKey?: string | null;
  onClose: () => void;
  onSaved?: (updated: Target) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [mode, setMode] = useState<ScheduleMode>("schedule");
  const [when, setWhen] = useState(() => initialWhenValue(target.scheduled_at, initialDayKey));
  const [autoSubmit, setAutoSubmit] = useState(target.auto_submit);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);

  const now = Date.now();
  const whenIso = mode === "schedule" ? fromLocalInput(when) : null;
  const inPast = mode === "schedule" && Boolean(whenIso) && !isFutureIso(whenIso, now);
  const timeInvalid = mode === "schedule" && (!whenIso || inPast);
  const eligible = mode === "schedule" && canAutoSubmit(target.risk_level, target.channel?.kind, !timeInvalid);
  const showAutoToggle = eligible || target.auto_submit;
  const effectiveAuto = mode === "schedule" && eligible ? autoSubmit : false;
  const canTurnAutoOn = eligible && !waitingForReview;
  const name = platformName(platform, target.platform_code, locale);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const submitNow = Date.now();
    const submitIso = mode === "schedule" ? fromLocalInput(when) : null;
    if (mode === "schedule" && (!submitIso || !isFutureIso(submitIso, submitNow))) {
      setError(t("errors.SCHEDULE_IN_PAST"));
      return;
    }

    const nextWhen = mode === "schedule" ? submitIso : null;
    const scheduleChanged = !sameInstant(nextWhen, target.scheduled_at);
    const nextAuto = mode === "schedule" && canAutoSubmit(target.risk_level, target.channel?.kind, true) ? autoSubmit : false;
    const autoChanged = mode === "schedule" && nextAuto !== target.auto_submit;

    if (!scheduleChanged && !autoChanged) {
      onClose();
      return;
    }

    const body: Record<string, unknown> = {};
    if (scheduleChanged) body.scheduled_at = nextWhen;
    if (autoChanged) body.auto_submit = nextAuto;

    setBusy(true);
    setError(null);
    try {
      const updated = await api<Target>(`/publish-targets/${encodeURIComponent(target.id)}`, {
        method: "PATCH",
        body,
      });
      void client.invalidateQueries({ queryKey: keys.calendarAll });
      void client.invalidateQueries({ queryKey: keys.jobsAll });
      void client.invalidateQueries({ queryKey: keys.job(target.job_id) });
      void client.invalidateQueries({ queryKey: keys.analyticsAll });
      notify(t(mode === "now" ? "publish.schedule.unscheduled" : "publish.schedule.saved"));
      onSaved?.(updated);
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("publish.schedule.targetTitle", { platform: name })}
      description={t("publish.schedule.targetDescription")}
    >
      <form onSubmit={submit} className="flex flex-col gap-4">
        {target.scheduled_at && (
          <SegmentedControl
            aria-label={t("publish.schedule.modeAria")}
            selectedKeys={[mode]}
            onSelectionChange={(selected) => {
              const [key] = [...selected];
              if (key === "schedule" || key === "now") {
                setMode(key);
                setError(null);
              }
            }}
            className="self-start"
          >
            <SegmentedControlItem id="schedule">{t("publish.schedule.modeScheduled")}</SegmentedControlItem>
            <SegmentedControlItem id="now">{t("publish.schedule.modeNow")}</SegmentedControlItem>
          </SegmentedControl>
        )}

        {mode === "schedule" ? (
          <Input
            label={t("publish.create.when")}
            type="datetime-local"
            value={when}
            onChange={(value) => {
              setWhen(value);
              setError(null);
            }}
            hint={inPast ? t("errors.SCHEDULE_IN_PAST") : t("publish.create.whenHintTz", { tz: tzLabel })}
            isInvalid={timeInvalid}
            isRequired
          />
        ) : (
          <p className="rounded-xl bg-background-secondary-default px-3 py-2.5 text-body-2-regular text-text-secondary">
            {t("publish.schedule.runNowHint")}
          </p>
        )}

        {mode === "schedule" && showAutoToggle && (
          <div className="flex flex-col gap-1.5 rounded-xl bg-background-secondary-default px-3 py-2.5">
            <Switch
              size="sm"
              isSelected={effectiveAuto}
              isDisabled={!effectiveAuto && !canTurnAutoOn}
              onChange={(checked) => {
                setAutoSubmit(checked);
                setError(null);
              }}
            >
              <span className="inline-flex items-center gap-1.5">
                <RiFlashlightLine className="size-4 text-status-purple-text" aria-hidden />
                {t("publish.create.autoSubmit")}
              </span>
            </Switch>
            <p className="text-caption-1-regular text-text-tertiary">
              {waitingForReview ? t("publish.schedule.autoSubmitNeedsReview") : t("publish.create.autoSubmitHint")}
            </p>
          </div>
        )}

        {mode === "schedule" && !showAutoToggle && (
          <p className="text-caption-1-regular text-text-tertiary">{t("publish.schedule.autoSubmitIneligible")}</p>
        )}

        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            leadingIcon={mode === "now" ? RiTimeLine : RiCalendarLine}
            disabled={busy || timeInvalid}
          >
            {busy
              ? t("common.saving")
              : mode === "now"
                ? t("publish.schedule.confirmNow")
                : t("publish.schedule.save")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/**
 * Move every pending target of a publish job to a new time (or clear their schedule so they run now).
 * Uses `PATCH /api/v1/publish-jobs/{id}` (docs/05 §4, docs/09 §2).
 */
export function RescheduleJobModal({
  job,
  onClose,
  onSaved,
}: {
  job: Job;
  onClose: () => void;
  onSaved: (updated: Job) => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const pendingCount = job.targets.filter((target) => target.state === "pending").length;
  const hasAnyScheduled = Boolean(job.scheduled_at) || job.targets.some((target) => target.state === "pending" && target.scheduled_at);
  const [mode, setMode] = useState<ScheduleMode>("schedule");
  const [when, setWhen] = useState(() => initialWhenValue(job.scheduled_at));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);

  const now = Date.now();
  const whenIso = mode === "schedule" ? fromLocalInput(when) : null;
  const inPast = mode === "schedule" && Boolean(whenIso) && !isFutureIso(whenIso, now);
  const timeInvalid = mode === "schedule" && (!whenIso || inPast);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const submitNow = Date.now();
    const submitIso = mode === "schedule" ? fromLocalInput(when) : null;
    if (mode === "schedule" && (!submitIso || !isFutureIso(submitIso, submitNow))) {
      setError(t("errors.SCHEDULE_IN_PAST"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api<Job>(`/publish-jobs/${encodeURIComponent(job.id)}`, {
        method: "PATCH",
        body: { scheduled_at: mode === "schedule" ? submitIso : null },
      });
      void client.invalidateQueries({ queryKey: keys.calendarAll });
      void client.invalidateQueries({ queryKey: keys.jobsAll });
      void client.invalidateQueries({ queryKey: keys.analyticsAll });
      notify(t(mode === "now" ? "publish.schedule.jobUnscheduled" : "publish.schedule.jobSaved"));
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("publish.schedule.jobTitle")}
      description={t("publish.schedule.jobDescription", { count: pendingCount })}
    >
      <form onSubmit={submit} className="flex flex-col gap-4">
        {hasAnyScheduled && (
          <SegmentedControl
            aria-label={t("publish.schedule.modeAria")}
            selectedKeys={[mode]}
            onSelectionChange={(selected) => {
              const [key] = [...selected];
              if (key === "schedule" || key === "now") {
                setMode(key);
                setError(null);
              }
            }}
            className="self-start"
          >
            <SegmentedControlItem id="schedule">{t("publish.schedule.modeScheduled")}</SegmentedControlItem>
            <SegmentedControlItem id="now">{t("publish.schedule.modeNow")}</SegmentedControlItem>
          </SegmentedControl>
        )}

        {mode === "schedule" ? (
          <Input
            label={t("publish.create.when")}
            type="datetime-local"
            value={when}
            onChange={(value) => {
              setWhen(value);
              setError(null);
            }}
            hint={inPast ? t("errors.SCHEDULE_IN_PAST") : t("publish.create.whenHintTz", { tz: tzLabel })}
            isInvalid={timeInvalid}
            isRequired
          />
        ) : (
          <p className="rounded-xl bg-background-secondary-default px-3 py-2.5 text-body-2-regular text-text-secondary">
            {t("publish.schedule.runNowHint")}
          </p>
        )}

        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            leadingIcon={mode === "now" ? RiTimeLine : RiCalendarLine}
            disabled={busy || timeInvalid || pendingCount === 0}
          >
            {busy
              ? t("common.saving")
              : mode === "now"
                ? t("publish.schedule.confirmNow")
                : t("publish.schedule.save")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
