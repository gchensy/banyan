"use client";

import { RiAlertFill, RiFlashlightLine, RiPlugLine, RiSendPlaneLine, RiTimeLine, RiWifiOffLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { Switch } from "@/components/base/switch/switch";
import { api, ApiError, errorMessage } from "@/lib/api";
import { fromLocalInput, isFutureIso, localTimeZoneLabel, toLocalInput } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { canAutoSubmit } from "@/lib/publish";
import {
  keys,
  platformName,
  useAccounts,
  useAllAccountChannels,
  useChannels,
  type Account,
  type Channel,
  type Content,
  type Job,
  type Platform,
} from "@/lib/queries";

import { channelDisplayName } from "../channels/labels";
import { VARIANT_STATUS } from "../contents/labels";
import { AppLink, navigate } from "../link";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { SelectField } from "../ui/select-field";

/**
 * A random UUID v4. `crypto.randomUUID()` only exists in secure contexts, and Banyan may be served
 * over plain HTTP on a LAN address; `getRandomValues` works everywhere.
 */
function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/** Accounts a job can post from: not disabled, not expired (docs/05 §7). */
function usable(account: Account): boolean {
  return account.status === "active" || account.status === "expiring";
}

/**
 * Create a publish job from the editor (docs/05 §4, §9): which approved variants go to which
 * accounts and channels, now or at a time. Warns if a selected browser-extension channel is offline
 * or unhealthy and lets the person switch to the manual channel on the spot.
 */
export function PublishDialog({
  content,
  platforms,
  onClose,
}: {
  content: Content;
  platforms: Platform[];
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const accounts = useAccounts();
  const channels = useChannels();
  const links = useAllAccountChannels(accounts.data);
  const [key] = useState(newKey);
  const approved = content.variants.filter((v) => v.status === "approved");
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(approved.map((v) => v.platform_code)));
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [pickedChannel, setPickedChannel] = useState<Record<string, string>>({});
  const [scheduled, setScheduled] = useState(false);
  const [when, setWhen] = useState(() => toLocalInput(new Date(Date.now() + 60 * 60_000)));
  const [customSchedule, setCustomSchedule] = useState<Set<string>>(() => new Set());
  const [targetWhen, setTargetWhen] = useState<Record<string, string>>({});
  const [autoSubmitMap, setAutoSubmitMap] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tzLabel = useMemo(() => localTimeZoneLabel(), []);

  const manualChannel = channels.data?.find((c) => c.built_in && c.kind === "manual");

  const ordered = platforms
    .map((p) => ({ platform: p, variant: content.variants.find((v) => v.platform_code === p.code) }))
    .filter((row): row is { platform: Platform; variant: NonNullable<typeof row.variant> } => Boolean(row.variant));

  function accountsOf(code: string): Account[] {
    return (accounts.data ?? []).filter((a) => a.platform_code === code && usable(a));
  }

  /** The account picked by hand, else the platform's default, else none (the person must choose). */
  function accountFor(code: string): Account | undefined {
    const list = accountsOf(code);
    return list.find((a) => a.id === picked[code]) ?? list.find((a) => a.is_default);
  }

  /** Channels an account can publish through on this platform (linked channels + built-in manual). */
  function channelOptionsFor(account: Account | undefined, platform: Platform): {
    options: Channel[];
    defaultChannel: Channel | undefined;
    rawDefaultChannel: Channel | undefined;
    effective: Channel | undefined;
  } {
    if (!account) {
      return { options: [], defaultChannel: manualChannel, rawDefaultChannel: manualChannel, effective: manualChannel };
    }
    const allLinks = links.byAccount.get(account.id) ?? [];
    const rawDefaultChannel = allLinks.find((link) => link.is_default_publish)?.channel ?? manualChannel;
    const accountLinks = allLinks.filter(
      (link) => platform.risk_level !== "high" || link.channel.kind === "extension" || link.channel.kind === "manual",
    );
    const defaultLink = accountLinks.find((link) => link.is_default_publish);
    const defaultChannel = defaultLink?.channel ?? manualChannel;
    const list: Channel[] = [];
    for (const link of accountLinks) {
      if (link.channel.enabled || link.channel.id === defaultChannel?.id) {
        list.push(link.channel);
      }
    }
    if (manualChannel && !list.some((c) => c.id === manualChannel.id)) {
      list.push(manualChannel);
    }
    const overrideId = pickedChannel[platform.code];
    const effective = (overrideId ? list.find((c) => c.id === overrideId) : undefined) ?? defaultChannel;
    return { options: list, defaultChannel, rawDefaultChannel, effective };
  }

  const selected = ordered.filter((row) => chosen.has(row.platform.code) && row.variant.status === "approved");
  const missingAccount = selected.find((row) => !accountFor(row.platform.code));
  const now = Date.now();
  const whenIso = scheduled ? fromLocalInput(when) : null;
  const whenInPast = scheduled && Boolean(whenIso) && !isFutureIso(whenIso, now);
  const whenInvalid = scheduled && (!whenIso || whenInPast);

  function targetScheduleState(code: string, checkNow = now) {
    const hasCustom = customSchedule.has(code);
    const customIso = hasCustom ? fromLocalInput(targetWhen[code] ?? "") : null;
    const customInPast = hasCustom && Boolean(customIso) && !isFutureIso(customIso, checkNow);
    const customInvalid = hasCustom && (!customIso || customInPast);
    const effectiveIso = hasCustom ? customIso : whenIso;
    const effectiveValid = hasCustom ? !customInvalid : !whenInvalid;
    return { hasCustom, customIso, customInPast, customInvalid, effectiveIso, effectiveValid };
  }

  const anyCustomInvalid = selected.some((row) => targetScheduleState(row.platform.code).customInvalid);
  const hasAnyCustomSchedule = selected.some((row) => customSchedule.has(row.platform.code));

  const selectedChannels = selected
    .map((row) => {
      const account = accountFor(row.platform.code);
      const { effective } = channelOptionsFor(account, row.platform);
      return { platformCode: row.platform.code, channel: effective };
    })
    .filter((entry): entry is { platformCode: string; channel: Channel } => Boolean(entry.channel));

  const disabledExt = [
    ...new Set(
      selectedChannels
        .filter((e) => e.channel.kind === "extension" && !e.channel.enabled)
        .map((e) => e.channel.name),
    ),
  ];
  const offlineExt = [
    ...new Set(
      selectedChannels
        .filter(
          (e) =>
            e.channel.kind === "extension" &&
            e.channel.enabled &&
            (e.channel.health_status === "down" || !e.channel.paired_at),
        )
        .map((e) => e.channel.name),
    ),
  ];
  const degradedExt = [
    ...new Set(
      selectedChannels
        .filter((e) => e.channel.kind === "extension" && e.channel.enabled && e.channel.health_status === "degraded")
        .map((e) => e.channel.name),
    ),
  ];

  function switchUnhealthyToManual() {
    if (!manualChannel) return;
    setPickedChannel((previous) => {
      const next = { ...previous };
      for (const entry of selectedChannels) {
        if (
          entry.channel.kind === "extension" &&
          (!entry.channel.enabled || !entry.channel.paired_at || entry.channel.health_status !== "ok")
        ) {
          next[entry.platformCode] = manualChannel.id;
        }
      }
      return next;
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const submitNow = Date.now();
    const submitJobIso = scheduled ? fromLocalInput(when) : null;
    if (!selected.length || missingAccount) return;
    if (scheduled && (!submitJobIso || !isFutureIso(submitJobIso, submitNow))) {
      setError(t("errors.SCHEDULE_IN_PAST"));
      return;
    }
    for (const row of selected) {
      if (customSchedule.has(row.platform.code)) {
        const customIso = fromLocalInput(targetWhen[row.platform.code] ?? "");
        if (!customIso || !isFutureIso(customIso, submitNow)) {
          const name = platformName(row.platform, row.platform.code, locale);
          setError(`${name}${t("common.colon")}${t("errors.SCHEDULE_IN_PAST")}`);
          return;
        }
      }
    }
    setBusy(true);
    setError(null);
    try {
      const job = await api<Job>("/publish-jobs", {
        method: "POST",
        headers: { "Idempotency-Key": key },
        body: {
          content_id: content.id,
          targets: selected.map((row) => {
            const account = accountFor(row.platform.code);
            const { effective, rawDefaultChannel } = channelOptionsFor(account, row.platform);
            const override = effective && effective.id !== rawDefaultChannel?.id ? effective.id : undefined;
            const customIso = customSchedule.has(row.platform.code)
              ? fromLocalInput(targetWhen[row.platform.code] ?? "")
              : null;
            const effectiveIso = customIso ?? submitJobIso;
            const allowAuto = canAutoSubmit(row.platform.risk_level, effective?.kind, isFutureIso(effectiveIso, submitNow));
            return {
              platform: row.platform.code,
              account_id: account?.id,
              ...(override ? { channel_id: override } : {}),
              ...(customIso ? { scheduled_at: customIso } : {}),
              auto_submit: allowAuto ? Boolean(autoSubmitMap[row.platform.code]) : false,
            };
          }),
          scheduled_at: submitJobIso,
        },
      });
      client.setQueryData(keys.job(job.id), job);
      void client.invalidateQueries({ queryKey: keys.jobsAll });
      void client.invalidateQueries({ queryKey: keys.calendarAll });
      void client.invalidateQueries({ queryKey: keys.analyticsAll });
      onClose();
      navigate(`/publish/${job.id}`);
    } catch (err) {
      // A refusal names the platform at fault (docs/09 §2); say which one.
      const code = err instanceof ApiError ? (err.details as { platform?: unknown } | undefined)?.platform : undefined;
      const message = errorMessage(err, t);
      setError(
        typeof code === "string"
          ? `${platformName(platforms.find((p) => p.code === code), code, locale)}${t("common.colon")}${message}`
          : message,
      );
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} title={t("publish.create.title")} description={t("publish.create.description")} wide>
      <form onSubmit={submit} className="flex flex-col gap-5">
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1.5 text-body-medium text-text-primary">{t("publish.create.targets")}</legend>
          {ordered.map(({ platform, variant }) => {
            const ok = variant.status === "approved";
            const list = accountsOf(platform.code);
            const account = accountFor(platform.code);
            const on = ok && chosen.has(platform.code);
            const { options: chOptions, defaultChannel, effective } = channelOptionsFor(account, platform);
            const showChannelSelect = on && account && chOptions.length > 1;
            const extUnhealthy =
              on &&
              effective?.kind === "extension" &&
              (!effective.enabled || effective.health_status !== "ok" || !effective.paired_at);
            const sched = targetScheduleState(platform.code);
            const autoEligible =
              on &&
              Boolean(account) &&
              canAutoSubmit(platform.risk_level, effective?.kind, Boolean(sched.effectiveIso) && sched.effectiveValid);
            const showSubRow = on && Boolean(account);
            return (
              <div
                key={platform.code}
                className="flex flex-col gap-2 rounded-xl bg-background-primary-default px-3 py-2 shadow-xs dark:bg-background-tertiary-default"
              >
                <div className="flex flex-wrap items-center gap-3">
                  <Checkbox
                    isSelected={on}
                    isDisabled={!ok}
                    onChange={(value) =>
                      setChosen((previous) => {
                        const next = new Set(previous);
                        if (value) next.add(platform.code);
                        else next.delete(platform.code);
                        return next;
                      })
                    }
                  >
                    <span className="flex items-center gap-2">
                      <PlatformMark code={platform.code} platform={platform} size="sm" />
                      {platformName(platform, platform.code, locale)}
                      {platform.risk_level === "high" && (
                        <Chip variant="caption" color="orange">
                          {t("publish.risk.high")}
                        </Chip>
                      )}
                    </span>
                  </Checkbox>
                  <div className="ms-auto flex min-w-[200px] items-center gap-2">
                    {!ok ? (
                      <span className="text-caption-1-regular text-text-tertiary">
                        {t("publish.create.notApproved", { status: t(VARIANT_STATUS[variant.status].label) })}
                      </span>
                    ) : list.length === 0 ? (
                      <span className="text-caption-1-regular text-text-error-primary">{t("publish.create.noAccount")}</span>
                    ) : (
                      <SelectField
                        size="sm"
                        className="w-full"
                        value={account?.id ?? null}
                        onChange={(id) => {
                          setPicked((previous) => ({ ...previous, [platform.code]: id }));
                          setPickedChannel((previous) => {
                            const next = { ...previous };
                            delete next[platform.code];
                            return next;
                          });
                        }}
                        options={list.map((a) => ({
                          id: a.id,
                          label: a.is_default ? `${a.display_name} · ${t("accounts.default")}` : a.display_name,
                        }))}
                        isDisabled={!on}
                      />
                    )}
                  </div>
                </div>
                {showSubRow && (
                  <div className="flex flex-col gap-2 border-t border-separator-border pt-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Checkbox
                        isSelected={sched.hasCustom}
                        onChange={(enabled) => {
                          setCustomSchedule((previous) => {
                            const next = new Set(previous);
                            if (enabled) next.add(platform.code);
                            else next.delete(platform.code);
                            return next;
                          });
                          if (enabled && !targetWhen[platform.code]) {
                            setTargetWhen((previous) => ({
                              ...previous,
                              [platform.code]: scheduled && when ? when : toLocalInput(new Date(Date.now() + 60 * 60_000)),
                            }));
                          }
                          setError(null);
                        }}
                      >
                        <span className="inline-flex items-center gap-1 text-caption-1-medium text-text-secondary">
                          <RiTimeLine className="size-3.5" aria-hidden />
                          {t("publish.create.customTime")}
                        </span>
                      </Checkbox>
                      {showChannelSelect && (
                        <div className="flex flex-wrap items-center gap-2">
                          {extUnhealthy && (
                            <Chip variant="caption" color={effective?.health_status === "down" || !effective?.enabled ? "rose" : "yellow"}>
                              {!effective?.enabled
                                ? t("channels.disabled")
                                : !effective?.paired_at
                                  ? t("publish.target.channelUnpaired")
                                  : effective.health_status === "down"
                                    ? t("publish.target.channelOffline")
                                    : t("publish.target.channelDegraded")}
                            </Chip>
                          )}
                          <SelectField
                            size="sm"
                            className="w-56"
                            aria-label={t("publish.create.channelLabel", {
                              platform: platformName(platform, platform.code, locale),
                            })}
                            value={effective?.id ?? null}
                            onChange={(id) => setPickedChannel((previous) => ({ ...previous, [platform.code]: id }))}
                            options={chOptions.map((c) => {
                              const label = channelDisplayName(c, t);
                              return {
                                id: c.id,
                                label: c.id === defaultChannel?.id ? t("publish.create.channelDefault", { name: label }) : label,
                              };
                            })}
                          />
                        </div>
                      )}
                    </div>
                    {sched.hasCustom && (
                      <Input
                        size="small"
                        type="datetime-local"
                        aria-label={t("publish.create.customTimeAria", {
                          platform: platformName(platform, platform.code, locale),
                        })}
                        value={targetWhen[platform.code] ?? ""}
                        onChange={(value) => {
                          setTargetWhen((previous) => ({ ...previous, [platform.code]: value }));
                          setError(null);
                        }}
                        hint={
                          sched.customInPast
                            ? t("errors.SCHEDULE_IN_PAST")
                            : t("publish.create.customTimeHint", { tz: tzLabel })
                        }
                        isInvalid={sched.customInvalid}
                      />
                    )}
                    {autoEligible && (
                      <div className="flex flex-col gap-0.5 rounded-lg bg-background-secondary-default px-2.5 py-2">
                        <Switch
                          size="sm"
                          isSelected={Boolean(autoSubmitMap[platform.code])}
                          onChange={(checked) =>
                            setAutoSubmitMap((previous) => ({ ...previous, [platform.code]: checked }))
                          }
                        >
                          <span className="inline-flex items-center gap-1 text-caption-1-medium text-text-primary">
                            <RiFlashlightLine className="size-3.5 text-status-purple-text" aria-hidden />
                            {t("publish.create.autoSubmit")}
                          </span>
                        </Switch>
                        <span className="text-caption-1-regular text-text-tertiary">
                          {t("publish.create.autoSubmitHint")}
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {approved.length === 0 && <p className="text-body-2-regular text-text-tertiary">{t("publish.create.noneApproved")}</p>}
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption-1-regular text-text-tertiary">
            <span>{t("publish.create.channelHint")}</span>
            <AppLink
              href="/settings/channels"
              onClick={onClose}
              className="inline-flex items-center gap-1 text-text-secondary underline underline-offset-2 hover:text-text-primary"
            >
              <RiPlugLine className="size-3.5" aria-hidden />
              {t("publish.create.manageChannels")}
            </AppLink>
          </p>
        </fieldset>

        {(disabledExt.length > 0 || offlineExt.length > 0 || degradedExt.length > 0) && (
          <div
            role="alert"
            className="flex flex-col gap-2 rounded-xl bg-status-orange-background p-3 text-body-2-regular text-status-orange-text"
          >
            <p className="flex items-center gap-2 text-body-2-medium">
              {offlineExt.length > 0 ? (
                <RiWifiOffLine className="size-4 shrink-0" aria-hidden />
              ) : (
                <RiAlertFill className="size-4 shrink-0" aria-hidden />
              )}
              {t(
                offlineExt.length > 0 && disabledExt.length === 0 && degradedExt.length === 0
                  ? "publish.create.extensionOfflineTitle"
                  : "publish.create.extensionIssueTitle",
              )}
            </p>
            {disabledExt.length > 0 && (
              <p>{t("publish.create.extensionDisabledBody", { names: disabledExt.join(t("common.listSeparator")) })}</p>
            )}
            {offlineExt.length > 0 && (
              <p>{t("publish.create.extensionOfflineBody", { names: offlineExt.join(t("common.listSeparator")) })}</p>
            )}
            {degradedExt.length > 0 && (
              <p>{t("publish.create.extensionDegradedBody", { names: degradedExt.join(t("common.listSeparator")) })}</p>
            )}
            {manualChannel && (
              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                <Button variant="secondary" size="xs" onClick={switchUnhealthyToManual}>
                  {t("publish.create.useManualInstead")}
                </Button>
                <AppLink
                  href="/settings/channels"
                  onClick={onClose}
                  className="text-caption-1-medium underline underline-offset-2"
                >
                  {t("publish.create.manageChannels")}
                </AppLink>
              </div>
            )}
          </div>
        )}

        <div className="flex flex-col gap-2">
          <Checkbox
            isSelected={scheduled}
            onChange={(value) => {
              setScheduled(value);
              setError(null);
            }}
          >
            {t("publish.create.schedule")}
          </Checkbox>
          {scheduled && (
            <Input
              type="datetime-local"
              aria-label={t("publish.create.when")}
              value={when}
              onChange={(value) => {
                setWhen(value);
                setError(null);
              }}
              hint={whenInPast ? t("errors.SCHEDULE_IN_PAST") : t("publish.create.whenHintTz", { tz: tzLabel })}
              isInvalid={whenInvalid}
            />
          )}
          {!scheduled && hasAnyCustomSchedule && (
            <p className="text-caption-1-regular text-text-tertiary">
              {t("publish.create.customOnlyNote", { tz: tzLabel })}
            </p>
          )}
        </div>

        <FormError
          message={
            error ??
            (missingAccount
              ? t("publish.create.chooseAccount", {
                  platform: platformName(missingAccount.platform, missingAccount.platform.code, locale),
                })
              : null)
          }
        />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            leadingIcon={RiSendPlaneLine}
            disabled={busy || !selected.length || Boolean(missingAccount) || whenInvalid || anyCustomInvalid}
          >
            {busy ? t("common.saving") : t("publish.create.submit", { count: selected.length })}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
