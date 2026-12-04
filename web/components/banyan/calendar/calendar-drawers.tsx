"use client";

import {
  RiAlertFill,
  RiCalendarLine,
  RiCloseCircleLine,
  RiExternalLinkLine,
  RiFileAddLine,
  RiFileTextLine,
  RiFlashlightLine,
  RiLightbulbLine,
  RiPencilLine,
  RiSendPlaneLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Switch } from "@/components/base/switch/switch";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, formatDay, isFutureIso, localTimeZoneLabel } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { canAutoSubmit } from "@/lib/publish";
import {
  keys,
  platformName,
  type CalendarIdea,
  type CalendarTarget,
  type ContentListItem,
  type Platform,
  type Target,
} from "@/lib/queries";

import { ContentStatusChip, contentTypeLabel } from "../contents/labels";
import { IDEA_STATUS, ScoreChip } from "../ideas/labels";
import { AppLink, appLink } from "../link";
import { PlatformMark } from "../platform-mark";
import { CANCELLABLE, JobStatusChip, TargetStateChip } from "../publish/labels";
import { ConfirmDelete } from "../ui/confirm";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";

const SIMPLE_TARGET_ERRORS: ReadonlySet<string> = new Set([
  "CHANNEL_DISABLED",
  "CHANNEL_DOWN",
  "EXTENSION_OFFLINE",
  "CONTENT_DELETED",
  "NOT_PUBLISHED",
  "OUTCOME_UNKNOWN",
]);

const FALLBACK_API_ERRORS: ReadonlySet<string> = new Set([
  "ACCOUNT_INACTIVE",
  "VALIDATION_FAILED",
]);

function calendarErrorText(code: string, t: ReturnType<typeof useI18n>["t"]): string {
  if (SIMPLE_TARGET_ERRORS.has(code)) return t(`targetErrors.${code}` as MessageKey);
  if (FALLBACK_API_ERRORS.has(code)) return t(`errors.${code}` as MessageKey);
  return t("calendar.drawer.errorNote", { code });
}

function channelLabel(channel: CalendarTarget["channel"], t: ReturnType<typeof useI18n>["t"]): string {
  if (!channel || channel.kind === "manual") return t("publish.channel.manual");
  return channel.name;
}

/**
 * Inspect and act on a calendar publish target: view details, toggle `auto_submit` when eligible,
 * open reschedule modal, cancel the target or its entire job, or jump to the publish job / editor.
 */
export function TargetDetailDrawer({
  target,
  platform,
  onClose,
  onReschedule,
}: {
  target: CalendarTarget;
  platform: Platform | undefined;
  onClose: () => void;
  onReschedule: (target: CalendarTarget) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cancelMode, setCancelMode] = useState<"target" | "job" | null>(null);
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);

  const name = platformName(platform, target.platform_code, locale);
  const cancellable = CANCELLABLE.has(target.state);
  const hasFutureSchedule = isFutureIso(target.scheduled_at);
  const autoEligible =
    target.reschedulable && canAutoSubmit(target.risk_level, target.channel?.kind, hasFutureSchedule);
  const showAutoToggle = target.reschedulable && Boolean(target.scheduled_at) && (autoEligible || target.auto_submit);

  async function invalidateAfterChange() {
    await Promise.all([
      client.invalidateQueries({ queryKey: keys.calendarAll }),
      client.invalidateQueries({ queryKey: keys.jobsAll }),
      client.invalidateQueries({ queryKey: keys.job(target.job_id) }),
      client.invalidateQueries({ queryKey: keys.analyticsAll }),
    ]);
  }

  async function toggleAutoSubmit(next: boolean) {
    setBusy(true);
    setError(null);
    try {
      await api<Target>(`/publish-targets/${encodeURIComponent(target.id)}`, {
        method: "PATCH",
        body: { auto_submit: next },
      });
      await invalidateAfterChange();
      notify(t(next ? "publish.target.autoSubmitEnabled" : "publish.target.autoSubmitDisabled"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Drawer
        isOpen
        onClose={onClose}
        title={target.content_title || t("contents.untitled")}
        footer={
          <>
            {target.reschedulable && (
              <Button
                variant="secondary"
                size="small"
                leadingIcon={RiCalendarLine}
                disabled={busy}
                onClick={() => onReschedule(target)}
              >
                {t("publish.target.reschedule")}
              </Button>
            )}
            <ButtonLink
              size="small"
              leadingIcon={RiSendPlaneLine}
              {...appLink(`/publish/${target.job_id}?target=${target.id}`)}
            >
              {t("calendar.drawer.openJob")}
            </ButtonLink>
          </>
        }
      >
        <div className="flex flex-wrap items-center gap-2">
          <TargetStateChip state={target.state} />
          <JobStatusChip status={target.job_status} />
          {target.auto_submit && (
            <Chip variant="caption" color="purple" className="gap-1">
              <RiFlashlightLine className="size-3.5" aria-hidden />
              {t("publish.target.autoSubmitBadge")}
            </Chip>
          )}
          {target.risk_level === "high" && (
            <Chip variant="caption" color="orange">
              {t("publish.risk.high")}
            </Chip>
          )}
        </div>

        <FormError message={error} />

        {target.waiting_for_review && (
          <div className="flex flex-col gap-1.5 rounded-xl bg-status-yellow-background px-3 py-2.5 text-body-2-medium text-status-yellow-text">
            <span className="flex items-start gap-2">
              <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>{t("publish.target.changed")}</span>
            </span>
            <AppLink
              href={`/contents/${target.content_id}?platform=${target.platform_code}`}
              className="inline-flex items-center gap-1 self-start underline underline-offset-2"
            >
              <RiPencilLine className="size-4" aria-hidden />
              {t("publish.target.review")}
            </AppLink>
          </div>
        )}

        {target.error_code && (
          <div className="rounded-xl bg-status-rose-background px-3 py-2.5 text-body-2-medium text-status-rose-text">
            {calendarErrorText(target.error_code, t)}
          </div>
        )}

        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2.5 rounded-2xl bg-background-secondary-default p-4 text-body-2-regular">
          <dt className="text-text-tertiary">{t("calendar.drawer.platform")}</dt>
          <dd className="flex items-center gap-2 text-text-primary">
            <PlatformMark code={target.platform_code} platform={platform} size="sm" />
            <span>{name}</span>
          </dd>

          <dt className="text-text-tertiary">{t("calendar.drawer.account")}</dt>
          <dd className="min-w-0 truncate text-text-primary">
            {target.account.display_name}
            {target.account.handle ? ` (@${target.account.handle.replace(/^@/, "")})` : ""}
          </dd>

          <dt className="text-text-tertiary">{t("calendar.drawer.channel")}</dt>
          <dd className="flex flex-wrap items-center gap-2 text-text-primary">
            <span>{channelLabel(target.channel, t)}</span>
            {target.channel && target.channel.kind === "extension" && target.channel.health_status === "down" && (
              <Chip variant="caption" color="rose">
                {t("publish.target.channelOffline")}
              </Chip>
            )}
            {target.channel && target.channel.kind === "extension" && target.channel.health_status === "degraded" && (
              <Chip variant="caption" color="yellow">
                {t("publish.target.channelDegraded")}
              </Chip>
            )}
          </dd>

          <dt className="text-text-tertiary">{t("contents.columns.type")}</dt>
          <dd className="text-text-primary">{t(contentTypeLabel(target.content_type))}</dd>

          <dt className="text-text-tertiary">
            {target.state === "success" ? t("calendar.drawer.publishedAt") : t("calendar.drawer.scheduledAt")}
          </dt>
          <dd className="flex flex-col text-text-primary">
            <span className="tabular-nums">{formatDateTime(target.at, locale)}</span>
            <span className="text-caption-1-regular text-text-tertiary">{tzLabel}</span>
          </dd>
        </dl>

        {target.reschedulable && (
          <section className="flex flex-col gap-2 rounded-2xl bg-background-secondary-default p-4">
            <h3 className="text-body-medium text-text-primary">{t("calendar.drawer.autoSubmitTitle")}</h3>
            {showAutoToggle ? (
              <>
                <Switch
                  size="sm"
                  isSelected={target.auto_submit}
                  isDisabled={busy || (!target.auto_submit && (!autoEligible || target.waiting_for_review))}
                  onChange={(checked) => void toggleAutoSubmit(checked)}
                >
                  {t("publish.create.autoSubmit")}
                </Switch>
                <p className="text-caption-1-regular text-text-tertiary">
                  {target.waiting_for_review
                    ? t("publish.schedule.autoSubmitNeedsReview")
                    : t("publish.create.autoSubmitHint")}
                </p>
              </>
            ) : (
              <p className="text-caption-1-regular text-text-tertiary">{t("publish.schedule.autoSubmitIneligible")}</p>
            )}
          </section>
        )}

        <section className="flex flex-col gap-2">
          <AppLink
            href={`/contents/${target.content_id}?platform=${target.platform_code}`}
            className="inline-flex items-center gap-1.5 text-body-2-medium text-text-primary underline underline-offset-2 hover:text-accent-500"
          >
            <RiPencilLine className="size-4" aria-hidden />
            {t("publish.job.openContent")}
          </AppLink>
          {target.post_url && (
            <a
              href={target.post_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-body-2-medium text-text-primary underline underline-offset-2 hover:text-accent-500"
            >
              <RiExternalLinkLine className="size-4" aria-hidden />
              {t("publish.target.openPost")}
            </a>
          )}
          {!target.post_url && target.filled_url && (
            <a
              href={target.filled_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-body-2-medium text-text-primary underline underline-offset-2 hover:text-accent-500"
            >
              <RiExternalLinkLine className="size-4" aria-hidden />
              {t("publish.extensionFilled.openTab")}
            </a>
          )}
        </section>

        {cancellable && (
          <section className="flex flex-col gap-2 border-t border-separator-border pt-4">
            <h3 className="text-caption-1-medium text-text-tertiary">{t("calendar.drawer.cancelSection")}</h3>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="secondary"
                size="small"
                leadingIcon={RiCloseCircleLine}
                disabled={busy}
                onClick={() => setCancelMode("target")}
              >
                {t("calendar.drawer.cancelTarget")}
              </Button>
              {target.job_status !== "cancelled" && (
                <Button
                  variant="secondary"
                  size="small"
                  leadingIcon={RiCloseCircleLine}
                  disabled={busy}
                  onClick={() => setCancelMode("job")}
                >
                  {t("publish.job.cancel")}
                </Button>
              )}
            </div>
          </section>
        )}
      </Drawer>

      <ConfirmDelete
        isOpen={cancelMode === "target"}
        onClose={() => setCancelMode(null)}
        title={t("calendar.drawer.cancelTargetTitle")}
        description={t("calendar.drawer.cancelTargetBody", { platform: name })}
        confirmLabel={t("calendar.drawer.cancelTarget")}
        icon={RiCloseCircleLine}
        onConfirm={async () => {
          await api(`/publish-targets/${encodeURIComponent(target.id)}/cancel`, { method: "POST", body: {} });
          await invalidateAfterChange();
          notify(t("calendar.drawer.targetCancelled"));
        }}
      />

      <ConfirmDelete
        isOpen={cancelMode === "job"}
        onClose={() => setCancelMode(null)}
        title={t("publish.job.cancelTitle")}
        description={t("publish.job.cancelBody")}
        confirmLabel={t("publish.job.cancel")}
        icon={RiCloseCircleLine}
        onConfirm={async () => {
          await api(`/publish-jobs/${encodeURIComponent(target.job_id)}/cancel`, { method: "POST", body: {} });
          await invalidateAfterChange();
          notify(t("publish.job.cancelled"));
        }}
      />
    </>
  );
}

/**
 * Inspect and reschedule a scheduled idea on the calendar, jump to its linked contents or `/ideas`,
 * or convert it directly into a new content draft.
 */
export function IdeaDetailDrawer({
  idea,
  linkedContents,
  onClose,
  onConvertToContent,
}: {
  idea: CalendarIdea;
  linkedContents: ContentListItem[];
  onClose: () => void;
  onConvertToContent: (idea: CalendarIdea) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [day, setDay] = useState(idea.scheduled_for);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function saveDay(nextDay: string | null) {
    if (nextDay === idea.scheduled_for) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api(`/ideas/${encodeURIComponent(idea.id)}`, {
        method: "PATCH",
        body: { scheduled_for: nextDay },
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.calendarAll }),
        client.invalidateQueries({ queryKey: keys.ideasAll }),
      ]);
      notify(t(nextDay ? "calendar.ideaRescheduled" : "calendar.ideaUnscheduled"));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void saveDay(day || null);
  }

  return (
    <Drawer
      isOpen
      onClose={onClose}
      title={idea.title}
      footer={
        <>
          <ButtonLink variant="secondary" size="small" leadingIcon={RiLightbulbLine} {...appLink("/ideas")}>
            {t("calendar.drawer.openIdeas")}
          </ButtonLink>
          <Button size="small" leadingIcon={RiFileAddLine} onClick={() => onConvertToContent(idea)}>
            {t("ideas.toContent.button")}
          </Button>
        </>
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        <Chip variant="caption" color={IDEA_STATUS[idea.status].color}>
          {t(IDEA_STATUS[idea.status].label)}
        </Chip>
        <ScoreChip score={idea.score} />
        <span className="text-caption-1-regular text-text-tertiary">{formatDay(idea.scheduled_for, locale)}</span>
      </div>

      {idea.topics.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {idea.topics.map((topic) => (
            <Chip key={topic} variant="caption" color="soft">
              #{topic}
            </Chip>
          ))}
        </div>
      )}

      <form onSubmit={submit} className="flex flex-col gap-3 rounded-2xl bg-background-secondary-default p-4">
        <Input
          label={t("ideas.form.scheduledFor")}
          type="date"
          value={day}
          onChange={setDay}
        />
        <FormError message={error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" size="small" leadingIcon={RiCalendarLine} disabled={busy || !day || day === idea.scheduled_for}>
            {busy ? t("common.saving") : t("publish.schedule.save")}
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={busy}
            onClick={() => void saveDay(null)}
          >
            {t("calendar.drawer.clearIdeaDate")}
          </Button>
        </div>
      </form>

      {linkedContents.length > 0 && (
        <section className="flex flex-col gap-2">
          <h3 className="text-body-medium text-text-primary">{t("calendar.drawer.linkedContents")}</h3>
          <ul className="flex flex-col gap-1.5">
            {linkedContents.map((content) => (
              <li key={content.id}>
                <AppLink
                  href={`/contents/${content.id}`}
                  className="flex items-center justify-between gap-2 rounded-xl bg-background-secondary-default px-3 py-2 text-body-2-medium text-text-primary hover:bg-background-secondary-hover"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <RiFileTextLine className="size-4 shrink-0 text-foreground-icon-secondary" aria-hidden />
                    <span className="truncate">{content.title || t("contents.untitled")}</span>
                  </span>
                  <ContentStatusChip status={content.status} />
                </AppLink>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Drawer>
  );
}
