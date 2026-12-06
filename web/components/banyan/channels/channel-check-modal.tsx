"use client";

import {
  RiAlertLine,
  RiCheckboxCircleLine,
  RiLinkM,
  RiLoader4Line,
  RiMagicLine,
  RiPulseLine,
  RiRefreshLine,
  RiToolsLine,
  RiUserAddLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  CONTENT_TYPES,
  keys,
  platformName,
  type Account,
  type AccountChannel,
  type Channel,
  type ChannelCheck,
  type DiscoveredAccount,
  type DiscoveredTool,
  type Platform,
} from "@/lib/queries";

import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { channelConfiguredPlatform, isHighRiskPlatform } from "./channel-config-fields";
import { ChannelHealthChip } from "./labels";

const NONE_SLOT = "__none__";

const MAPPABLE_SLOTS = [
  { key: "check_login", labelKey: "channels.config.toolSlot.check_login" as MessageKey, isPublish: false },
  { key: "account_profile", labelKey: "channels.config.toolSlot.account_profile" as MessageKey, isPublish: false },
  { key: "post_metrics", labelKey: "channels.config.toolSlot.post_metrics" as MessageKey, isPublish: false },
  { key: "publish", labelKey: "channels.config.toolSlot.publish" as MessageKey, isPublish: true },
  { key: "list_accounts", labelKey: "channels.config.toolSlot.list_accounts" as MessageKey, isPublish: false },
] as const;

function currentToolMapOf(channel: Channel): Record<string, string> {
  const raw = channel.config_public?.tool_map;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(raw)) {
    if (typeof v === "string" && v.trim()) out[k] = v.trim();
  }
  return out;
}

/** Heuristic matcher mapping discovered MCP tool names to Banyan capability slots. */
function suggestToolMap(
  tools: readonly DiscoveredTool[],
  existing: Record<string, string>,
  highRisk: boolean,
): Record<string, string> {
  const next: Record<string, string> = { ...existing };
  const rules: { slot: string; patterns: RegExp[]; skip?: boolean }[] = [
    { slot: "check_login", patterns: [/check.?login/i, /login.?status/i, /auth.?status/i, /whoami/i, /check.?auth/i] },
    { slot: "account_profile", patterns: [/account.?profile/i, /user.?profile/i, /my.?profile/i, /get.?profile/i, /user.?info/i] },
    { slot: "post_metrics", patterns: [/post.?metrics/i, /note.?detail/i, /post.?detail/i, /video.?stat/i, /metrics/i] },
    { slot: "list_accounts", patterns: [/list.?accounts/i, /get.?accounts/i] },
    { slot: "publish", patterns: [/^publish/i, /publish.?(note|post|video|article|dynamic)/i, /create.?post/i], skip: highRisk },
  ];

  for (const rule of rules) {
    if (rule.skip || next[rule.slot]) continue;
    const match = tools.find((tool) =>
      rule.patterns.some((pattern) => pattern.test(tool.name) || pattern.test(tool.description)),
    );
    if (match) next[rule.slot] = match.name;
  }
  return next;
}

function remoteStatusColor(status: DiscoveredAccount["status"]): "lime" | "yellow" | "rose" | "neutral" {
  if (status === "active") return "lime";
  if (status === "expiring") return "yellow";
  if (status === "expired") return "rose";
  return "neutral";
}

/**
 * Interactive Test & Discover panel for `mcp` and `api` channels (`POST /api/v1/channels/{id}/check`).
 * Reused in both the standalone Check modal and Step 2 of the channel creation wizard.
 */
export function ChannelCheckPanel({
  channel,
  accounts,
  platforms,
  boundLinks,
  autoRun = false,
  onChannelUpdated,
}: {
  channel: Channel;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  boundLinks: readonly AccountChannel[];
  autoRun?: boolean;
  onChannelUpdated?: (next: Channel) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [liveChannel, setLiveChannel] = useState<Channel>(channel);
  const [result, setResult] = useState<ChannelCheck | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [draftToolMap, setDraftToolMap] = useState<Record<string, string>>(() => currentToolMapOf(channel));
  const [stdioAck, setStdioAck] = useState(false);
  const [applyingMap, setApplyingMap] = useState(false);
  const [mapError, setMapError] = useState<string | null>(null);

  const autoRanRef = useRef(false);

  const configuredPlatform = channelConfiguredPlatform(liveChannel);
  const highRiskChannel = isHighRiskPlatform(configuredPlatform, platforms);
  const isStdioMcp =
    liveChannel.kind === "mcp" && String(liveChannel.config_public?.transport ?? "").toLowerCase() === "stdio";

  const savedToolMap = useMemo(() => currentToolMapOf(liveChannel), [liveChannel]);
  const toolMapDirty = useMemo(() => {
    const keysA = Object.keys(draftToolMap).filter((k) => draftToolMap[k]?.trim());
    const keysB = Object.keys(savedToolMap).filter((k) => savedToolMap[k]?.trim());
    if (keysA.length !== keysB.length) return true;
    return keysA.some((k) => draftToolMap[k]?.trim() !== savedToolMap[k]?.trim());
  }, [draftToolMap, savedToolMap]);

  const runCheck = useCallback(async () => {
    setChecking(true);
    setError(null);
    try {
      const checkOut = await api<ChannelCheck>(`/channels/${encodeURIComponent(liveChannel.id)}/check`, {
        method: "POST",
        body: {},
      });
      setResult(checkOut);
      setLiveChannel(checkOut.channel);
      setDraftToolMap(currentToolMapOf(checkOut.channel));
      onChannelUpdated?.(checkOut.channel);
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setChecking(false);
    }
  }, [liveChannel.id, client, onChannelUpdated, t]);

  useEffect(() => {
    if (autoRun && !autoRanRef.current) {
      autoRanRef.current = true;
      void runCheck();
    }
  }, [autoRun, runCheck]);

  function assignToolToSlot(toolName: string, slot: string) {
    setMapError(null);
    setDraftToolMap((previous) => {
      const next = { ...previous };
      for (const [k, v] of Object.entries(next)) {
        if (v === toolName) delete next[k];
      }
      if (slot !== NONE_SLOT) next[slot] = toolName;
      return next;
    });
  }

  function slotOfTool(toolName: string): string {
    for (const [k, v] of Object.entries(draftToolMap)) {
      if (v === toolName) return k;
    }
    return NONE_SLOT;
  }

  function handleAutoSuggest() {
    if (!result?.tools?.length) return;
    setMapError(null);
    setDraftToolMap((previous) => suggestToolMap(result.tools ?? [], previous, highRiskChannel));
  }

  async function applyToolMap() {
    if (!toolMapDirty) {
      notify(t("channels.check.toolMapUnchanged"), "info");
      return;
    }
    if (isStdioMcp && !stdioAck) {
      setMapError(t("channels.config.stdioRiskRequired"));
      return;
    }
    setApplyingMap(true);
    setMapError(null);
    try {
      const cleanedToolMap: Record<string, string> = {};
      for (const [k, v] of Object.entries(draftToolMap)) {
        if (!v.trim()) continue;
        if (highRiskChannel && (k === "publish" || k.startsWith("publish:"))) continue;
        cleanedToolMap[k] = v.trim();
      }
      const nextPublic = {
        ...(liveChannel.config_public ?? {}),
        tool_map: cleanedToolMap,
      };
      const updated = await api<Channel>(`/channels/${encodeURIComponent(liveChannel.id)}`, {
        method: "PATCH",
        body: {
          config_public: nextPublic,
          ...(isStdioMcp ? { acknowledge_stdio_risk: true } : {}),
        },
      });
      setLiveChannel(updated);
      setDraftToolMap(currentToolMapOf(updated));
      setStdioAck(false);
      onChannelUpdated?.(updated);
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(t("channels.check.appliedToolMap"));
    } catch (err) {
      setMapError(errorMessage(err, t));
    } finally {
      setApplyingMap(false);
    }
  }

  const tools = result?.tools ?? [];
  const remoteAccounts = result?.remote_accounts ?? [];

  const availableSlots = useMemo(() => {
    const slots: { key: string; label: string }[] = MAPPABLE_SLOTS.filter(
      (slot) => !(highRiskChannel && slot.isPublish),
    ).map((slot) => ({ key: slot.key, label: t(slot.labelKey) }));

    if (!highRiskChannel) {
      const configuredObj = configuredPlatform
        ? platforms.find((p) => p.code === configuredPlatform)
        : undefined;
      const supportedSet = configuredObj ? new Set(Object.keys(configuredObj.content_types)) : null;
      for (const ct of CONTENT_TYPES) {
        if (supportedSet && !supportedSet.has(ct)) continue;
        slots.push({
          key: `publish:${ct}`,
          label: t("channels.config.toolSlotPublishType", { type: t(`contentType.${ct}`), code: ct }),
        });
      }
    }
    return slots;
  }, [highRiskChannel, configuredPlatform, platforms, t]);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-background-secondary-default px-4 py-3 dark:bg-background-tertiary-default">
        <div className="flex flex-wrap items-center gap-2">
          <ChannelHealthChip channel={result ? { ...liveChannel, health_status: result.health_status } : liveChannel} />
          {result && (
            <span className="text-caption-1-regular text-text-tertiary">
              {t("channels.check.checkedAt", { time: formatDateTime(result.checked_at, locale) })}
            </span>
          )}
        </div>
        <Button
          type="button"
          size="small"
          variant={result ? "secondary" : "primary"}
          leadingIcon={checking ? RiLoader4Line : result ? RiRefreshLine : RiPulseLine}
          disabled={checking}
          onClick={() => void runCheck()}
        >
          {checking ? t("channels.check.running") : result ? t("channels.check.rerun") : t("channels.check.run")}
        </Button>
      </div>

      <FormError message={error} />

      {result?.health_error && (
        <p
          role="alert"
          className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2 text-body-2-regular text-status-orange-text"
        >
          <RiAlertLine className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{result.health_error}</span>
        </p>
      )}

      {result?.rate_limited && (
        <p className="rounded-xl bg-status-yellow-background px-3 py-2 text-body-2-regular text-status-yellow-text">
          {typeof result.retry_after_s === "number"
            ? t("channels.check.rateLimited", { seconds: Math.ceil(result.retry_after_s) })
            : t("channels.check.rateLimitedGeneric")}
        </p>
      )}

      {liveChannel.kind === "api" && result && result.health_status !== "ok" && (
        <p className="text-caption-1-regular text-text-secondary">{t("channels.check.apiNoCredsHint")}</p>
      )}

      {liveChannel.kind === "mcp" && result && (
        <section className="flex flex-col gap-3 rounded-2xl border border-separator-border p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-body-semibold text-text-primary">
              <RiToolsLine className="size-4 text-foreground-icon-secondary" aria-hidden />
              {t("channels.check.toolsTitle", { count: tools.length })}
            </h3>
            {tools.length > 0 && (
              <Button
                type="button"
                size="xs"
                variant="secondary"
                leadingIcon={RiMagicLine}
                onClick={handleAutoSuggest}
              >
                {t("channels.check.autoSuggest")}
              </Button>
            )}
          </div>

          {tools.length === 0 ? (
            <p className="text-caption-1-regular text-text-tertiary">{t("channels.check.toolsEmpty")}</p>
          ) : (
            <>
              <ul className="flex flex-col gap-2">
                {tools.map((tool) => {
                  const mappedSlot = slotOfTool(tool.name);
                  const knownSlot = mappedSlot === NONE_SLOT || availableSlots.some((slot) => slot.key === mappedSlot);
                  const slotOptions = [
                    { id: NONE_SLOT, label: t("channels.check.mapNone") },
                    ...availableSlots.map((slot) => ({ id: slot.key, label: slot.label })),
                    ...(!knownSlot ? [{ id: mappedSlot, label: mappedSlot }] : []),
                  ];
                  return (
                    <li
                      key={tool.name}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-background-secondary-default px-3 py-2 dark:bg-background-tertiary-default"
                    >
                      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span className="truncate font-mono text-body-2-medium text-text-primary">{tool.name}</span>
                        {tool.description && (
                          <span className="line-clamp-2 text-caption-1-regular text-text-tertiary">
                            {tool.description}
                          </span>
                        )}
                      </div>
                      <SelectField
                        size="sm"
                        className="w-56 shrink-0"
                        aria-label={t("channels.check.mapAs")}
                        value={mappedSlot}
                        onChange={(slot) => assignToolToSlot(tool.name, slot)}
                        options={slotOptions}
                      />
                    </li>
                  );
                })}
              </ul>

              {isStdioMcp && toolMapDirty && (
                <div className="rounded-xl bg-status-orange-background px-3 py-2 text-status-orange-text">
                  <Checkbox isSelected={stdioAck} onChange={setStdioAck}>
                    <span className="text-caption-1-medium text-status-orange-text">
                      {t("channels.check.stdioApplyAck")}
                    </span>
                  </Checkbox>
                </div>
              )}

              <FormError message={mapError} />

              <div className="flex justify-end">
                <Button
                  type="button"
                  size="small"
                  leadingIcon={RiCheckboxCircleLine}
                  disabled={!toolMapDirty || applyingMap || (isStdioMcp && !stdioAck)}
                  onClick={() => void applyToolMap()}
                >
                  {applyingMap ? t("channels.check.applyingToolMap") : t("channels.check.applyToolMap")}
                </Button>
              </div>
            </>
          )}
        </section>
      )}

      {result && (
        <section className="flex flex-col gap-3 rounded-2xl border border-separator-border p-3.5">
          <h3 className="flex items-center gap-1.5 text-body-semibold text-text-primary">
            <RiUserAddLine className="size-4 text-foreground-icon-secondary" aria-hidden />
            {t("channels.check.accountsTitle", { count: remoteAccounts.length })}
          </h3>
          {remoteAccounts.length === 0 ? (
            <p className="text-caption-1-regular text-text-tertiary">{t("channels.check.accountsEmpty")}</p>
          ) : (
            <ul className="flex flex-col gap-2.5">
              {remoteAccounts.map((remote) => (
                <DiscoveredAccountRow
                  key={`${remote.platform}:${remote.remote_account_id}`}
                  channel={liveChannel}
                  remote={remote}
                  accounts={accounts}
                  platforms={platforms}
                  boundLinks={boundLinks}
                />
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}

function DiscoveredAccountRow({
  channel,
  remote,
  accounts,
  platforms,
  boundLinks,
}: {
  channel: Channel;
  remote: DiscoveredAccount;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  boundLinks: readonly AccountChannel[];
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const platform = platforms.find((p) => p.code === remote.platform);
  const highRisk = isHighRiskPlatform(remote.platform, platforms);
  const matchingLocal = useMemo(
    () => accounts.filter((a) => a.platform_code === remote.platform),
    [accounts, remote.platform],
  );
  const alreadyBoundLink = boundLinks.find((link) => link.remote_account_id === remote.remote_account_id);

  const [selectedLocalId, setSelectedLocalId] = useState<string>(() => {
    const byHandle = remote.handle
      ? matchingLocal.find((a) => a.handle?.replace(/^@/, "").toLowerCase() === remote.handle?.replace(/^@/, "").toLowerCase())
      : undefined;
    return byHandle?.id ?? matchingLocal[0]?.id ?? "";
  });
  const [defaultPublish, setDefaultPublish] = useState(!highRisk);
  const [defaultCollect, setDefaultCollect] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const effectiveLocalId =
    matchingLocal.some((a) => a.id === selectedLocalId) ? selectedLocalId : (matchingLocal[0]?.id ?? "");

  async function bindExisting() {
    if (!effectiveLocalId) return;
    const localAccount = matchingLocal.find((a) => a.id === effectiveLocalId);
    const existingLink = boundLinks.find((l) => l.account_id === effectiveLocalId);
    const targetPublish = highRisk ? false : defaultPublish;
    setBusy(true);
    setError(null);
    try {
      await api(`/channels/${encodeURIComponent(channel.id)}/accounts`, {
        method: "POST",
        body: {
          account_ids: [effectiveLocalId],
          remote_account_ids: { [effectiveLocalId]: remote.remote_account_id },
          is_default_publish: targetPublish,
          is_default_collect: defaultCollect,
        },
      });
      if (
        existingLink &&
        (existingLink.is_default_publish !== targetPublish || existingLink.is_default_collect !== defaultCollect)
      ) {
        await api(`/accounts/${encodeURIComponent(effectiveLocalId)}/channels/${encodeURIComponent(channel.id)}`, {
          method: "PATCH",
          body: {
            is_default_publish: targetPublish,
            is_default_collect: defaultCollect,
          },
        });
      }
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      await client.invalidateQueries({ queryKey: keys.channels });
      notify(
        t("channels.check.boundOneSuccess", {
          remote: remote.display_name || remote.handle || remote.remote_account_id,
          account: localAccount?.display_name ?? effectiveLocalId,
        }),
      );
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  async function createAndBind() {
    setBusy(true);
    setError(null);
    try {
      const created = await api<Account>("/accounts", {
        method: "POST",
        body: {
          platform_code: remote.platform,
          display_name: remote.display_name || remote.handle || remote.remote_account_id,
          handle: remote.handle ?? null,
          avatar_url: remote.avatar_url ?? null,
          profile_url: remote.profile_url ?? null,
        },
      });
      // Refresh accounts right away so even if linking below fails (e.g. 409 REMOTE_ACCOUNT_ALREADY_LINKED),
      // the newly created local account appears in the selector instead of retrying POST /accounts.
      await client.invalidateQueries({ queryKey: keys.accounts });
      await api(`/channels/${encodeURIComponent(channel.id)}/accounts`, {
        method: "POST",
        body: {
          account_ids: [created.id],
          remote_account_ids: { [created.id]: remote.remote_account_id },
          is_default_publish: highRisk ? false : defaultPublish,
          is_default_collect: defaultCollect,
        },
      });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      await client.invalidateQueries({ queryKey: keys.channels });
      notify(t("channels.check.createdAndBoundSuccess", { account: created.display_name }));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const label = remote.display_name || remote.handle || remote.remote_account_id;
  const pName = platformName(platform, remote.platform, locale);

  return (
    <li className="flex flex-col gap-2.5 rounded-xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2.5">
          <PlatformMark code={remote.platform} platform={platform} size="sm" />
          <div className="flex min-w-0 flex-col gap-0.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="truncate text-body-medium text-text-primary">{label}</span>
              {remote.handle && (
                <span className="truncate text-caption-1-regular text-text-tertiary">
                  @{remote.handle.replace(/^@/, "")}
                </span>
              )}
              <Chip variant="caption" color={remoteStatusColor(remote.status)}>
                {remote.status === "unknown"
                  ? t("channels.health.unknown")
                  : t(`accounts.status.${remote.status}`)}
              </Chip>
              {alreadyBoundLink && (
                <Chip variant="caption" color="lime">
                  {t("channels.check.alreadyBound")}
                </Chip>
              )}
            </div>
            <span className="font-mono text-caption-1-regular text-text-tertiary">
              {pName} · {t("channels.check.remoteId", { id: remote.remote_account_id })}
            </span>
          </div>
        </div>
      </div>

      {remote.capabilities && remote.capabilities.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {remote.capabilities.map((cap) => (
            <Chip key={cap} variant="caption" color="soft" className="font-mono">
              {cap}
            </Chip>
          ))}
        </div>
      )}

      {!alreadyBoundLink && (
        <div className="flex flex-col gap-2 border-t border-separator-border pt-2">
          <div className="flex flex-wrap items-end gap-2">
            {matchingLocal.length > 0 ? (
              <>
                <SelectField
                  size="sm"
                  className="min-w-[200px] flex-1"
                  label={t("channels.check.localAccountLabel")}
                  value={effectiveLocalId}
                  onChange={setSelectedLocalId}
                  options={matchingLocal.map((a) => ({
                    id: a.id,
                    label: a.handle ? `${a.display_name} (@${a.handle.replace(/^@/, "")})` : a.display_name,
                  }))}
                />
                <Button
                  type="button"
                  size="small"
                  leadingIcon={RiLinkM}
                  disabled={busy || !effectiveLocalId}
                  onClick={() => void bindExisting()}
                >
                  {busy ? t("channels.check.binding") : t("channels.check.bindNow")}
                </Button>
              </>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 w-full">
                <span className="text-caption-1-regular text-text-secondary">
                  {t("channels.check.noMatchingLocal", { platform: pName })}
                </span>
                <Button
                  type="button"
                  size="small"
                  leadingIcon={RiUserAddLine}
                  disabled={busy}
                  onClick={() => void createAndBind()}
                >
                  {busy ? t("channels.check.binding") : t("channels.check.createAndBind")}
                </Button>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-4">
            <Checkbox
              isSelected={highRisk ? false : defaultPublish}
              isDisabled={highRisk}
              onChange={setDefaultPublish}
            >
              <span className="text-caption-1-medium text-text-secondary">{t("channels.check.defaultPublish")}</span>
            </Checkbox>
            <Checkbox isSelected={defaultCollect} onChange={setDefaultCollect}>
              <span className="text-caption-1-medium text-text-secondary">{t("channels.check.defaultCollect")}</span>
            </Checkbox>
          </div>
          {highRisk && (
            <p className="text-caption-1-regular text-status-orange-text">
              {t("channels.check.highRiskPublishDisabled")}
            </p>
          )}
        </div>
      )}

      <FormError message={error} />
    </li>
  );
}

/** Standalone modal triggered from `ChannelCard` ("Test & discover"). */
export function ChannelCheckModal({
  channel,
  accounts,
  platforms,
  boundLinks,
  onClose,
}: {
  channel: Channel;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  boundLinks: readonly AccountChannel[];
  onClose: () => void;
}) {
  const { t } = useI18n();
  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("channels.check.title", { name: channel.name })}
      description={t("channels.check.description")}
      size="xl"
    >
      <ChannelCheckPanel
        channel={channel}
        accounts={accounts}
        platforms={platforms}
        boundLinks={boundLinks}
        autoRun
      />
      <div className="flex justify-end">
        <Button type="button" onClick={onClose}>
          {t("common.close")}
        </Button>
      </div>
    </Modal>
  );
}
