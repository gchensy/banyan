"use client";

import {
  RiAlertFill,
  RiArrowLeftLine,
  RiCalendarLine,
  RiCheckDoubleLine,
  RiCloseCircleLine,
  RiHistoryLine,
  RiPencilLine,
  RiPlugLine,
  RiRefreshLine,
  RiWifiOffLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { StatusDot } from "@/components/base/badges/status-dot";
import { Button, ButtonLink, buttonStyles } from "@/components/base/buttons/button";
import { api, errorMessage, type Schemas } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { hasActiveTargets, nextPoll, POLL_MS } from "@/lib/publish";
import { keys, TERMINAL_STATES, useJob, usePlatforms, type Job, type Target } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { ContentPerformance } from "../analytics/content-performance";
import { useCurrentUser } from "../auth";
import { AppLink, appLink } from "../link";
import { PageHeader } from "../page";
import { CANCELLABLE, JobStatusChip, STATE_ORDER, TARGET_STATE } from "../publish/labels";
import { RescheduleJobModal } from "../publish/reschedule-modal";
import { TargetCard } from "../publish/target-card";
import type { ScreenProps } from "../routes";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { ErrorState, Skeleton } from "../ui/states";

/**
 * `/publish/[jobId]`: one card per target, what needs a person first (docs/10 §4). Polled every 3 s
 * until every target has finished. `?target=` highlights one target and opens its numbers.
 */
export function PublishJobScreen({ params }: ScreenProps) {
  const { t, locale } = useI18n();
  const { user } = useCurrentUser();
  const client = useQueryClient();
  const notify = useNotice();
  const job = useJob(params.jobId);
  const platforms = usePlatforms();
  const [focus] = useState(() => new URLSearchParams(window.location.search).get("target"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [rescheduling, setRescheduling] = useState(false);

  // Bring the highlighted target into view once it is on the page.
  const loaded = Boolean(job.data);
  useEffect(() => {
    if (loaded && focus) document.getElementById(`target-${focus}`)?.scrollIntoView({ block: "start" });
  }, [loaded, focus]);

  // A target published meanwhile (here, or elsewhere and seen by polling) changes the comparison.
  const published = job.data?.targets.filter((x) => x.state === "success").length ?? 0;
  useEffect(() => {
    if (published) void client.invalidateQueries({ queryKey: keys.analyticsAll });
  }, [published, client]);

  const groups = useMemo(() => {
    const targets = job.data?.targets ?? [];
    return STATE_ORDER.map((state) => ({ state, targets: targets.filter((x) => x.state === state) })).filter(
      (group) => group.targets.length > 0,
    );
  }, [job.data]);

  function setJob(next: Job) {
    client.setQueryData(keys.job(next.id), next);
    void client.invalidateQueries({ queryKey: keys.jobsAll, predicate: (q) => q.queryKey[1] === "list" });
    void client.invalidateQueries({ queryKey: keys.calendarAll });
    void client.invalidateQueries({ queryKey: keys.analyticsAll });
  }

  function replaceTarget(target: Target) {
    const current = client.getQueryData<Job>(keys.job(params.jobId));
    if (!current) return;
    setJob({ ...current, targets: current.targets.map((x) => (x.id === target.id ? target : x)) });
    // The job's own status is summarised from its targets on the server.
    void client.invalidateQueries({ queryKey: keys.job(params.jobId) });
  }

  if (job.isPending) {
    return (
      <>
        <Skeleton className="h-12 w-1/3" />
        <Skeleton className="h-[240px]" />
        <Skeleton className="h-[240px]" />
      </>
    );
  }
  if (job.isError) {
    return (
      <>
        <PageHeader
          title={t("publish.job.titleFallback")}
          actions={
            <ButtonLink variant="secondary" size="small" leadingIcon={RiArrowLeftLine} {...appLink("/publish")}>
              {t("common.back")}
            </ButtonLink>
          }
        />
        <ErrorState error={job.error} onRetry={() => void job.refetch()} />
      </>
    );
  }

  const data = job.data;
  // docs/05 §4: a batch confirm covers low and medium platforms only; high ones one by one.
  const batchable = data.targets.filter((x) => x.state === "ready" && x.risk_level !== "high");
  const reschedulable = data.targets.some((x) => x.state === "pending");
  const cancellable = data.targets.some((x) => CANCELLABLE.has(x.state));
  const running = nextPoll(data) === POLL_MS;
  const active = hasActiveTargets(data);

  const totalTargets = data.targets.length;
  const doneTargets = data.targets.filter((x) => TERMINAL_STATES.has(x.state)).length;
  const successCount = data.targets.filter((x) => x.state === "success").length;
  const failedCount = data.targets.filter((x) => x.state === "failed").length;
  const cancelledCount = data.targets.filter((x) => x.state === "cancelled").length;
  const needsHumanCount = data.targets.filter(
    (x) => x.state === "ready" || x.state === "awaiting_manual" || x.state === "unknown",
  ).length;
  const movingCount = totalTargets - doneTargets - needsHumanCount;

  const activeExtensionTargets = data.targets.filter(
    (x) => !TERMINAL_STATES.has(x.state) && x.channel?.kind === "extension",
  );
  const offlineChannels = [
    ...new Set(activeExtensionTargets.filter((x) => x.channel?.health_status === "down").map((x) => x.channel!.name)),
  ];
  const degradedChannels = [
    ...new Set(activeExtensionTargets.filter((x) => x.channel?.health_status === "degraded").map((x) => x.channel!.name)),
  ];
  const unpairedChannels = [
    ...new Set(activeExtensionTargets.filter((x) => x.channel?.health_status === "unknown").map((x) => x.channel!.name)),
  ];

  async function confirmAll() {
    setBusy(true);
    setError(null);
    try {
      const result = await api<Schemas["BatchConfirmOut"]>(`/publish-jobs/${encodeURIComponent(data.id)}/confirm`, {
        method: "POST",
        body: { target_ids: batchable.map((x) => x.id), confirmed: true },
      });
      setJob(result.job);
      notify(
        result.stale_target_ids.length
          ? t("publish.job.confirmedSome", { count: result.stale_target_ids.length })
          : t("publish.job.confirmedAll"),
        result.stale_target_ids.length ? "info" : "success",
      );
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title={data.content_title || t("contents.untitled")}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <JobStatusChip status={data.status} />
            <span>
              {data.scheduled_at
                ? t("publish.job.scheduledFor", { time: formatDateTime(data.scheduled_at, locale) })
                : t("publish.job.createdAt", { time: formatDateTime(data.created_at, locale) })}
            </span>
            {running && (
              <span className="inline-flex items-center gap-1.5 text-text-secondary">
                <StatusDot color="green" />
                {t("publish.job.live")}
              </span>
            )}
          </span>
        }
        actions={
          <>
            {active && !running && (
              <Button
                variant="secondary"
                size="small"
                leadingIcon={RiRefreshLine}
                disabled={job.isFetching}
                onClick={() => void job.refetch()}
              >
                {job.isFetching ? t("publish.job.refreshing") : t("publish.job.refresh")}
              </Button>
            )}
            <ButtonLink variant="secondary" size="small" leadingIcon={RiArrowLeftLine} {...appLink("/publish")}>
              {t("nav.publish")}
            </ButtonLink>
            <ButtonLink variant="secondary" size="small" leadingIcon={RiPencilLine} {...appLink(`/contents/${data.content_id}`)}>
              {t("publish.job.openContent")}
            </ButtonLink>
            {user.role === "admin" && (
              <AppLink
                href={`/admin/audit?job_id=${encodeURIComponent(data.id)}`}
                className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.secondary)}
              >
                <RiHistoryLine className={buttonStyles.icon.small} aria-hidden />
                <span className={buttonStyles.label.small}>{t("publish.job.viewAudit")}</span>
              </AppLink>
            )}
            {reschedulable && (
              <Button variant="secondary" size="small" leadingIcon={RiCalendarLine} onClick={() => setRescheduling(true)}>
                {data.scheduled_at ? t("publish.job.reschedule") : t("publish.job.schedule")}
              </Button>
            )}
            {cancellable && (
              <Button variant="secondary" size="small" leadingIcon={RiCloseCircleLine} onClick={() => setCancelling(true)}>
                {t("publish.job.cancel")}
              </Button>
            )}
            {batchable.length > 1 && (
              <Button size="small" leadingIcon={RiCheckDoubleLine} disabled={busy} onClick={() => void confirmAll()}>
                {t("publish.job.confirmAll", { count: batchable.length })}
              </Button>
            )}
          </>
        }
      />
      <FormError message={error} />

      {totalTargets > 0 && (
        <div
          aria-label={t("publish.job.progressAria")}
          className="flex flex-col gap-2.5 rounded-2xl bg-background-secondary-default px-4 py-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-body-2-medium text-text-primary tabular-nums">
              {t("publish.job.progress", { done: doneTargets, total: totalTargets })}
            </span>
            <div className="flex flex-wrap gap-1.5">
              {groups.map((group) => (
                <Chip key={group.state} variant="caption" color={TARGET_STATE[group.state].color}>
                  {t(TARGET_STATE[group.state].label)} {group.targets.length}
                </Chip>
              ))}
            </div>
          </div>
          <div className="flex h-2 w-full overflow-hidden rounded-full bg-background-tertiary-default">
            {successCount > 0 && (
              <span className="h-full bg-status-lime-text transition-[width] duration-300" style={{ width: `${(successCount / totalTargets) * 100}%` }} />
            )}
            {needsHumanCount > 0 && (
              <span className="h-full bg-status-yellow-text transition-[width] duration-300" style={{ width: `${(needsHumanCount / totalTargets) * 100}%` }} />
            )}
            {movingCount > 0 && (
              <span className="h-full bg-accent-500 transition-[width] duration-300" style={{ width: `${(movingCount / totalTargets) * 100}%` }} />
            )}
            {failedCount > 0 && (
              <span className="h-full bg-status-rose-text transition-[width] duration-300" style={{ width: `${(failedCount / totalTargets) * 100}%` }} />
            )}
            {cancelledCount > 0 && (
              <span className="h-full bg-text-tertiary/40 transition-[width] duration-300" style={{ width: `${(cancelledCount / totalTargets) * 100}%` }} />
            )}
          </div>
        </div>
      )}

      {offlineChannels.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-status-orange-background px-4 py-3 text-body-2-medium text-status-orange-text"
        >
          <span className="flex items-center gap-2">
            <RiWifiOffLine className="size-4 shrink-0" aria-hidden />
            {t("publish.job.extensionOfflineBanner", { names: offlineChannels.join(t("common.listSeparator")) })}
          </span>
          <AppLink href="/settings/channels" className="inline-flex items-center gap-1 underline underline-offset-2">
            <RiPlugLine className="size-4" aria-hidden />
            {t("publish.job.checkChannels")}
          </AppLink>
        </div>
      )}

      {degradedChannels.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-status-yellow-background px-4 py-3 text-body-2-medium text-status-yellow-text"
        >
          <span className="flex items-center gap-2">
            <RiAlertFill className="size-4 shrink-0" aria-hidden />
            {t("publish.job.extensionDegradedBanner", { names: degradedChannels.join(t("common.listSeparator")) })}
          </span>
          <AppLink href="/settings/channels" className="inline-flex items-center gap-1 underline underline-offset-2">
            <RiPlugLine className="size-4" aria-hidden />
            {t("publish.job.checkChannels")}
          </AppLink>
        </div>
      )}

      {unpairedChannels.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-status-yellow-background px-4 py-3 text-body-2-medium text-status-yellow-text"
        >
          <span className="flex items-center gap-2">
            <RiAlertFill className="size-4 shrink-0" aria-hidden />
            {t("publish.job.extensionUnpairedBanner", { names: unpairedChannels.join(t("common.listSeparator")) })}
          </span>
          <AppLink href="/settings/channels" className="inline-flex items-center gap-1 underline underline-offset-2">
            <RiPlugLine className="size-4" aria-hidden />
            {t("publish.job.checkChannels")}
          </AppLink>
        </div>
      )}

      {data.targets.some((x) => x.state === "ready" && x.risk_level === "high") && (
        <p className="px-1 text-caption-1-regular text-text-tertiary">{t("publish.job.highRiskNote")}</p>
      )}

      {groups.map((group) => (
        <section key={group.state} className="flex flex-col gap-3" aria-label={t(TARGET_STATE[group.state].label)}>
          <h2 className="px-1 text-body-medium text-text-secondary">
            {t(TARGET_STATE[group.state].label)} · {group.targets.length}
          </h2>
          {group.targets.map((target) => (
            <TargetCard
              key={target.id}
              target={target}
              contentId={data.content_id}
              platform={platforms.data?.find((p) => p.code === target.platform_code)}
              highlighted={target.id === focus}
              onChange={replaceTarget}
            />
          ))}
        </section>
      ))}

      {data.targets.some((x) => x.state === "success") && <ContentPerformance contentId={data.content_id} />}

      {rescheduling && (
        <RescheduleJobModal job={data} onClose={() => setRescheduling(false)} onSaved={setJob} />
      )}

      <Modal
        isOpen={cancelling}
        onClose={() => setCancelling(false)}
        title={t("publish.job.cancelTitle")}
        description={t("publish.job.cancelBody")}
      >
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setCancelling(false)}>
            {t("common.close")}
          </Button>
          <Button
            variant="danger"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                setJob(await api<Job>(`/publish-jobs/${encodeURIComponent(data.id)}/cancel`, { method: "POST", body: {} }));
                setCancelling(false);
                notify(t("publish.job.cancelled"));
              } catch (err) {
                setError(errorMessage(err, t));
                setCancelling(false);
              } finally {
                setBusy(false);
              }
            }}
          >
            {t("publish.job.cancel")}
          </Button>
        </div>
      </Modal>
    </>
  );
}
