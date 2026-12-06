"use client";

import {
  RiAlertFill,
  RiArrowGoForwardLine,
  RiCalendarLine,
  RiCheckboxCircleLine,
  RiCloseCircleLine,
  RiExternalLinkLine,
  RiFlashlightLine,
  RiLoader4Line,
  RiPencilLine,
  RiPlugLine,
  RiRefreshLine,
  RiSendPlaneLine,
  RiWifiOffLine,
} from "@remixicon/react";
import { useEffect, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Switch } from "@/components/base/switch/switch";
import { api, ApiError, errorMessage } from "@/lib/api";
import { formatDateTime, fromLocalInput, isFutureIso } from "@/lib/format";
import type { Locale, MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { canAutoSubmit, isTargetReschedulable, waitingForReview } from "@/lib/publish";
import { platformName, TERMINAL_STATES, type Platform, type Target } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AppLink } from "../link";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { CANCELLABLE, TargetStateChip } from "./labels";
import { targetErrorLines } from "./errors";
import { forgetCopiedSteps, ManualPackage, packageOf } from "./manual-package";
import { MetricsPanel } from "./metrics-panel";
import { RescheduleTargetModal } from "./reschedule-modal";

type Action = "confirm" | "cancel" | "retry" | "manual-done" | "resolve" | "reconcile" | "auto-submit";

/** Log events the backend writes (services/publishing.py); an unknown one shows as written. */
const EVENTS = new Set([
  "created",
  "variant_changed",
  "reapproved",
  "waiting_for_review",
  "filling",
  "ready",
  "awaiting_manual",
  "fill_error",
  "confirmed",
  "submitting",
  "success",
  "failed",
  "unknown",
  "reconcile",
  "cancelled",
  "retry",
  "rescheduled",
  "auto_submit_updated",
  "stale_payload",
  "missed",
  "due",
  "warning",
]);

const KNOWN_UNFILLED_FIELDS = new Set(["title", "body", "tags", "media", "cover", "thread"]);
const ISO_PREFIX = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

function detailText(detail: unknown, t: ReturnType<typeof useI18n>["t"], locale: Locale): string {
  if (detail == null) return "";
  if (typeof detail === "string") {
    return ISO_PREFIX.test(detail) ? formatDateTime(detail, locale) : detail;
  }
  if (typeof detail === "number") return String(detail);
  if (typeof detail === "object") {
    const obj = detail as Record<string, unknown>;
    if (typeof obj.auto_submit === "boolean") {
      return t(obj.auto_submit ? "publish.timeline.autoSubmitOn" : "publish.timeline.autoSubmitOff");
    }
    if (Array.isArray(obj.unfilled)) {
      const names = obj.unfilled
        .filter((f): f is string => typeof f === "string")
        .map((f) => (KNOWN_UNFILLED_FIELDS.has(f) ? t(`publish.extensionFilled.field.${f}` as MessageKey) : f));
      if (names.length > 0) return t("publish.timeline.unfilled", { fields: names.join(t("common.listSeparator")) });
    }
    if (obj.state === "published" || obj.state === "not_found" || obj.state === "still_unknown") {
      const stateLabel =
        obj.state === "published"
          ? t("publish.timeline.reconcilePublished")
          : obj.state === "not_found"
            ? t("publish.timeline.reconcileNotFound")
            : t("publish.timeline.reconcileStillUnknown");
      const parts = [stateLabel];
      if (typeof obj.round === "number") parts.push(t("publish.timeline.reconcileRound", { round: obj.round }));
      if (typeof obj.error === "string" && obj.error) parts.push(obj.error);
      return parts.join(" · ");
    }
    return Object.entries(obj)
      .map(([key, value]) => `${key}: ${String(value)}`)
      .join(", ");
  }
  return "";
}

/** One target of a job: its state, what the person can do about it, and its timeline (docs/10 §4). */
export function TargetCard({
  target,
  contentId,
  platform,
  highlighted,
  onChange,
}: {
  target: Target;
  contentId: string;
  platform: Platform | undefined;
  highlighted: boolean;
  onChange: (target: Target) => void;
}) {
  const { t, locale } = useI18n();
  const notify = useNotice();
  const [busy, setBusy] = useState<Action | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reconcileNote, setReconcileNote] = useState<string | null>(null);
  const [notPublished, setNotPublished] = useState(false);
  const [rescheduling, setRescheduling] = useState(false);
  const pkg = packageOf(target.payload);
  const errorLines = targetErrorLines(target, t);
  const reviewPending = waitingForReview(target);
  const reschedulable = isTargetReschedulable(target);
  const hasFutureSchedule = isFutureIso(target.scheduled_at);
  const autoSubmitEligible = reschedulable && canAutoSubmit(target.risk_level, target.channel?.kind, hasFutureSchedule);
  const showAutoToggle = reschedulable && Boolean(target.scheduled_at) && (autoSubmitEligible || target.auto_submit);

  // The copy progress is only useful while the post still has to go out (docs/10 §7).
  useEffect(() => {
    if (target.state === "success" || target.state === "cancelled") forgetCopiedSteps(target.id);
  }, [target.state, target.id]);
  const name = platformName(platform, target.platform_code, locale);
  const isExtension = target.channel?.kind === "extension";
  const channelHealth = target.channel?.health_status ?? "unknown";
  const active = !TERMINAL_STATES.has(target.state);
  const channelUnhealthy =
    active &&
    Boolean(target.channel) &&
    target.channel?.kind !== "manual" &&
    (isExtension ? channelHealth !== "ok" : channelHealth === "down" || channelHealth === "degraded");
  const showChannelSettingsOnFail =
    target.state === "failed" &&
    (isExtension ||
      target.error_code === "EXTENSION_OFFLINE" ||
      target.error_code === "CHANNEL_DOWN" ||
      target.error_code === "CHANNEL_DISABLED" ||
      target.error_code === "INVALID_CHANNEL_CONFIG" ||
      target.error_code === "MCP_TOOL_NOT_MAPPED" ||
      target.error_code === "MCP_TRANSPORT_DISABLED" ||
      target.error_code === "MCP_URL_BLOCKED" ||
      target.error_code === "HIGH_RISK_MCP_PUBLISH_FORBIDDEN");
  const canReconcile = target.channel?.kind === "api" || target.channel?.kind === "mcp";
  const profile =
    platform && target.account.handle
      ? platform.profile_url_template.replace("{handle}", encodeURIComponent(target.account.handle.replace(/^@/, "")))
      : null;

  async function act(action: Action, body?: Record<string, unknown>) {
    setBusy(action);
    setError(null);
    try {
      const updated = await api<Target>(`/publish-targets/${encodeURIComponent(target.id)}/${action}`, {
        method: "POST",
        body: body ?? {},
      });
      onChange(updated);
      return true;
    } catch (err) {
      setError(
        err instanceof ApiError && err.code === "STALE_PAYLOAD" ? t("publish.target.stale") : errorMessage(err, t),
      );
      return false;
    } finally {
      setBusy(null);
    }
  }

  async function reconcileNow() {
    setBusy("reconcile");
    setError(null);
    setReconcileNote(null);
    try {
      const updated = await api<Target>(`/publish-targets/${encodeURIComponent(target.id)}/reconcile`, {
        method: "POST",
        body: {},
      });
      onChange(updated);
      if (updated.state === "success") {
        notify(t("publish.unknown.reconcilePublished"));
      } else {
        const latest = [...updated.logs].reverse().find((entry) => entry.event === "reconcile");
        const detail =
          latest?.detail && typeof latest.detail === "object"
            ? (latest.detail as { state?: unknown; error?: unknown })
            : null;
        const message =
          detail?.state === "not_found"
            ? t("publish.unknown.reconcileNotFound")
            : typeof detail?.error === "string" && detail.error
              ? t("publish.unknown.reconcileStillUnknownDetail", { error: detail.error })
              : t("publish.unknown.reconcileStillUnknown");
        setReconcileNote(message);
        notify(message, "info");
      }
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(null);
    }
  }

  async function toggleAutoSubmit(next: boolean) {
    setBusy("auto-submit");
    setError(null);
    try {
      const updated = await api<Target>(`/publish-targets/${encodeURIComponent(target.id)}`, {
        method: "PATCH",
        body: { auto_submit: next },
      });
      onChange(updated);
      notify(t(next ? "publish.target.autoSubmitEnabled" : "publish.target.autoSubmitDisabled"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(null);
    }
  }

  return (
    <article
      id={`target-${target.id}`}
      className={cx(
        "flex scroll-mt-4 flex-col gap-4 rounded-2xl bg-background-secondary-default p-4",
        highlighted && "ring-2 ring-accent-500",
      )}
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <PlatformMark code={target.platform_code} platform={platform} />
          <div className="flex min-w-0 flex-col">
            <span className="flex flex-wrap items-center gap-2 text-headline-medium text-text-primary">
              {name}
              <TargetStateChip state={target.state} />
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
              {isExtension && active && channelHealth === "down" && (
                <Chip variant="caption" color="rose" className="gap-1">
                  <RiWifiOffLine className="size-3.5" aria-hidden />
                  {t("publish.target.channelOffline")}
                </Chip>
              )}
              {isExtension && active && channelHealth === "degraded" && (
                <Chip variant="caption" color="yellow" className="gap-1">
                  <RiAlertFill className="size-3.5" aria-hidden />
                  {t("publish.target.channelDegraded")}
                </Chip>
              )}
              {isExtension && active && channelHealth === "unknown" && (
                <Chip variant="caption" color="yellow">
                  {t("publish.target.channelUnpaired")}
                </Chip>
              )}
            </span>
            <span className="truncate text-caption-1-regular text-text-tertiary">
              {[
                target.account.display_name,
                target.channel ? t("publish.target.channel", { name: channelName(target.channel.kind, target.channel.name, t) }) : "",
                target.scheduled_at ? t("publish.target.scheduled", { time: formatDateTime(target.scheduled_at, locale) }) : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {reschedulable && (
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiCalendarLine}
              disabled={busy !== null}
              onClick={() => setRescheduling(true)}
            >
              {target.scheduled_at ? t("publish.target.reschedule") : t("publish.target.schedule")}
            </Button>
          )}
          {target.state === "ready" && (
            <Button
              size="small"
              leadingIcon={RiSendPlaneLine}
              disabled={busy !== null}
              onClick={() => void act("confirm", { confirmed: true })}
            >
              {t("publish.target.confirm")}
            </Button>
          )}
          {target.state === "failed" && (
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiArrowGoForwardLine}
              disabled={busy !== null}
              onClick={() => void act("retry")}
            >
              {t("publish.target.retry")}
            </Button>
          )}
          {CANCELLABLE.has(target.state) && (
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiCloseCircleLine}
              disabled={busy !== null}
              onClick={() => void act("cancel")}
            >
              {t("publish.target.cancel")}
            </Button>
          )}
        </div>
      </header>

      {!(target.state === "awaiting_manual" && pkg) && target.state !== "unknown" && <FormError message={error} />}

      {reviewPending && (
        <p className="flex flex-wrap items-center gap-2 rounded-xl bg-status-yellow-background px-3 py-2 text-body-2-medium text-status-yellow-text">
          {t("publish.target.changed")}
          <AppLink
            href={`/contents/${contentId}?platform=${target.platform_code}`}
            className="inline-flex items-center gap-1 underline underline-offset-2"
          >
            <RiPencilLine className="size-4" aria-hidden />
            {t("publish.target.review")}
          </AppLink>
        </p>
      )}

      {channelUnhealthy && target.channel && (
        <div
          role="alert"
          className={cx(
            "flex flex-wrap items-start justify-between gap-2 rounded-xl px-3 py-2.5 text-body-2-medium",
            channelHealth === "down"
              ? "bg-status-orange-background text-status-orange-text"
              : "bg-status-yellow-background text-status-yellow-text",
          )}
        >
          <span className="flex min-w-0 flex-1 items-start gap-2">
            {channelHealth === "down" ? (
              <RiWifiOffLine className="mt-0.5 size-4 shrink-0" aria-hidden />
            ) : (
              <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
            )}
            <span>
              {isExtension
                ? channelHealth === "down"
                  ? t(
                      target.state === "awaiting_manual"
                        ? "publish.target.extensionOfflineManualAlert"
                        : "publish.target.extensionOfflineAlert",
                    )
                  : channelHealth === "degraded"
                    ? t("publish.target.extensionDegradedAlert", { name: target.channel.name })
                    : t("publish.target.extensionUnpairedAlert", { name: target.channel.name })
                : t("publish.target.channelUnhealthyAlert", { name: target.channel.name })}
            </span>
          </span>
          <AppLink
            href="/settings/channels"
            className="inline-flex shrink-0 items-center gap-1 underline underline-offset-2"
          >
            <RiPlugLine className="size-4" aria-hidden />
            {t("publish.target.checkChannelSettings")}
          </AppLink>
        </div>
      )}

      {(target.state === "filling" || target.state === "submitting" || target.state === "validating") && (
        <p className="flex items-center gap-2 text-body-2-regular text-text-secondary">
          <RiLoader4Line className="size-4 animate-spin" aria-hidden />
          {target.state === "submitting"
            ? t("publish.target.submitting")
            : target.state === "filling" && isExtension
              ? t(
                  channelHealth === "down" || channelHealth === "unknown"
                    ? "publish.target.fillingExtensionOffline"
                    : "publish.target.fillingExtension",
                )
              : t("publish.target.filling")}
        </p>
      )}

      {target.state === "pending" && !reviewPending && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-background-primary-default px-3 py-2.5 shadow-2xs dark:bg-background-tertiary-default">
          <div className="flex min-w-0 flex-col gap-0.5">
            <span className="text-body-2-medium text-text-primary">
              {target.scheduled_at
                ? t("publish.target.scheduled", { time: formatDateTime(target.scheduled_at, locale) })
                : t("publish.target.pending")}
            </span>
            {target.scheduled_at && (
              <span className="text-caption-1-regular text-text-tertiary">{t("publish.target.pendingScheduled")}</span>
            )}
          </div>
          {showAutoToggle && (
            <Switch
              size="sm"
              isSelected={target.auto_submit}
              isDisabled={busy !== null || (!target.auto_submit && (!autoSubmitEligible || reviewPending))}
              onChange={(checked) => void toggleAutoSubmit(checked)}
            >
              <span className="text-caption-1-medium text-text-primary">{t("publish.create.autoSubmit")}</span>
            </Switch>
          )}
        </div>
      )}

      {target.state === "awaiting_manual" && pkg && (
        <ManualPackage
          target={target}
          pkg={pkg}
          platform={platform}
          busy={busy === "manual-done"}
          error={error}
          onDone={(postUrl, publishedAt) =>
            void act("manual-done", publishedAt ? { post_url: postUrl, published_at: publishedAt } : { post_url: postUrl })
          }
        />
      )}

      {target.state === "unknown" && (
        <div className="flex flex-col gap-3 rounded-xl bg-status-orange-background p-3 text-status-orange-text">
          <p className="flex items-start gap-2 text-body-2-medium">
            <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span className="flex flex-col gap-0.5">
              {t("publish.unknown.body")}
              {errorLines.map((line, i) => (
                <span key={i} className="text-body-2-regular">
                  {line}
                </span>
              ))}
            </span>
          </p>
          {profile && (
            <a
              href={profile}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 self-start text-body-2-medium underline underline-offset-2"
            >
              <RiExternalLinkLine className="size-4" aria-hidden />
              {t("publish.unknown.check", { platform: name })}
            </a>
          )}
          {canReconcile && (
            <div className="flex flex-col gap-1.5 rounded-xl bg-background-primary-default/80 p-3 text-text-primary dark:bg-background-tertiary-default/80">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-caption-1-regular text-text-secondary">{t("publish.unknown.reconcileHint")}</span>
                <Button
                  type="button"
                  size="small"
                  variant="secondary"
                  leadingIcon={busy === "reconcile" ? RiLoader4Line : RiRefreshLine}
                  disabled={busy !== null}
                  onClick={() => void reconcileNow()}
                >
                  {busy === "reconcile" ? t("publish.unknown.reconciling") : t("publish.unknown.reconcile")}
                </Button>
              </div>
              {reconcileNote && (
                <p role="status" className="text-caption-1-medium text-status-orange-text">
                  {reconcileNote}
                </p>
              )}
            </div>
          )}
          <ResolveForm busy={busy === "resolve"} onPublished={(url, when) => act("resolve", { outcome: "success", post_url: url, ...(when ? { published_at: when } : {}) })} />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="small"
              variant="secondary"
              disabled={busy !== null}
              onClick={() => setNotPublished(true)}
            >
              {t("publish.unknown.notPublished")}
            </Button>
          </div>
          <FormError message={error} />
        </div>
      )}

      {target.state === "success" && (
        <div className="flex flex-col gap-3">
          <p className="flex flex-wrap items-center gap-2 text-body-2-regular text-text-secondary">
            <RiCheckboxCircleLine className="size-4 text-status-lime-text" aria-hidden />
            {target.published_at && t("publish.target.publishedAt", { time: formatDateTime(target.published_at, locale) })}
            {target.post_url && (
              <a
                href={target.post_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-w-0 items-center gap-1 text-text-primary underline underline-offset-2"
              >
                <RiExternalLinkLine className="size-4 shrink-0" aria-hidden />
                <span className="truncate">{t("publish.target.openPost")}</span>
              </a>
            )}
          </p>
          <MetricsPanel target={target} platform={platform} startOpen={highlighted} />
        </div>
      )}

      {target.state === "failed" && errorLines.length > 0 && (
        <div className="flex flex-col gap-2 rounded-xl bg-status-rose-background px-3 py-2 text-body-2-medium text-status-rose-text">
          <ul className="flex flex-col gap-1">
            {errorLines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
          {showChannelSettingsOnFail && (
            <AppLink
              href="/settings/channels"
              className="inline-flex items-center gap-1 self-start text-caption-1-medium underline underline-offset-2"
            >
              <RiPlugLine className="size-3.5" aria-hidden />
              {t("publish.target.checkChannelSettings")}
            </AppLink>
          )}
        </div>
      )}

      <details className="group">
        <summary className="cursor-pointer text-caption-1-medium text-text-tertiary outline-none hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-border-focus-ring">
          {t("publish.timeline.title", { count: target.logs.length })}
        </summary>
        <ol className="mt-2 flex flex-col gap-1.5 border-s border-separator-border ps-3">
          {target.logs.map((entry, i) => (
            <li key={i} className="flex flex-wrap items-baseline gap-x-2 text-caption-1-regular">
              <span className="tabular-nums text-text-tertiary">{formatDateTime(entry.at, locale)}</span>
              <span className="text-text-primary">
                {EVENTS.has(entry.event) ? t(`publish.event.${entry.event}` as MessageKey) : entry.event}
              </span>
              {detailText(entry.detail, t, locale) && (
                <span className="break-all text-text-tertiary">{detailText(entry.detail, t, locale)}</span>
              )}
            </li>
          ))}
        </ol>
      </details>

      {rescheduling && (
        <RescheduleTargetModal
          target={target}
          platform={platform}
          waitingForReview={reviewPending}
          onClose={() => setRescheduling(false)}
          onSaved={onChange}
        />
      )}

      <Modal
        isOpen={notPublished}
        onClose={() => setNotPublished(false)}
        title={t("publish.unknown.notPublishedTitle")}
        description={t("publish.unknown.notPublishedBody", { platform: name })}
      >
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setNotPublished(false)}>
            {t("common.cancel")}
          </Button>
          <Button
            variant="danger"
            disabled={busy !== null}
            onClick={async () => {
              if (await act("resolve", { outcome: "failed" })) setNotPublished(false);
            }}
          >
            {t("publish.unknown.notPublished")}
          </Button>
        </div>
      </Modal>
    </article>
  );
}

function channelName(kind: string, name: string, t: ReturnType<typeof useI18n>["t"]): string {
  return kind === "manual" ? t("publish.channel.manual") : name;
}

function ResolveForm({ busy, onPublished }: { busy: boolean; onPublished: (url: string, when: string | null) => Promise<boolean> }) {
  const { t } = useI18n();
  const [url, setUrl] = useState("");
  const [when, setWhen] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (url.trim()) await onPublished(url.trim(), fromLocalInput(when));
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3 text-text-primary dark:bg-background-tertiary-default">
      <span className="text-body-medium">{t("publish.unknown.published")}</span>
      <Input label={t("publish.manual.postUrl")} type="url" placeholder="https://" value={url} onChange={setUrl} isRequired />
      <Input
        label={t("publish.manual.publishedAt")}
        type="datetime-local"
        value={when}
        onChange={setWhen}
        hint={t("publish.manual.publishedAtHint")}
      />
      <Button type="submit" size="small" className="self-start" disabled={busy || !url.trim()}>
        {t("publish.unknown.markPublished")}
      </Button>
    </form>
  );
}
