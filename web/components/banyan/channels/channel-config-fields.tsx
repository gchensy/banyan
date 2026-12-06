"use client";

import {
  RiAddLine,
  RiAlertFill,
  RiDeleteBinLine,
  RiEyeLine,
  RiEyeOffLine,
  RiLockLine,
  RiShieldCheckLine,
} from "@remixicon/react";
import { useMemo } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { CONTENT_TYPES, platformName, type Channel, type ContentType, type Platform } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { SelectField } from "../ui/select-field";

export type McpTransport = "stdio" | "http";
export type SecretsMode = "keep" | "replace" | "clear";

export interface SecretRow {
  id: number;
  key: string;
  value: string;
  visible: boolean;
}

export interface McpDraft {
  transport: McpTransport;
  command: string;
  args: string[];
  cwd: string;
  url: string;
  allowPrivateNetwork: boolean;
  platform: string;
  contentTypes: ContentType[];
  toolMap: Record<string, string>;
  timeoutS: string;
  maxConcurrency: string;
  protocolVersion: string;
  acknowledgeStdioRisk: boolean;
  secretsMode: SecretsMode;
  secretRows: SecretRow[];
}

export interface ApiDraft {
  apiBaseUrl: string;
  uploadBaseUrl: string;
  mediaUploadPath: string;
  allowPrivateNetwork: boolean;
  timeoutS: string;
  secretsMode: SecretsMode;
  secretRows: SecretRow[];
}

const ANY_PLATFORM = "__any__";

export const CORE_TOOL_SLOTS = [
  { key: "publish", labelKey: "channels.config.toolSlot.publish" as MessageKey, hintKey: "channels.config.toolSlot.publishHint" as MessageKey, isPublish: true },
  { key: "check_login", labelKey: "channels.config.toolSlot.check_login" as MessageKey, hintKey: "channels.config.toolSlot.check_loginHint" as MessageKey, isPublish: false },
  { key: "account_profile", labelKey: "channels.config.toolSlot.account_profile" as MessageKey, hintKey: "channels.config.toolSlot.account_profileHint" as MessageKey, isPublish: false },
  { key: "post_metrics", labelKey: "channels.config.toolSlot.post_metrics" as MessageKey, hintKey: "channels.config.toolSlot.post_metricsHint" as MessageKey, isPublish: false },
  { key: "list_accounts", labelKey: "channels.config.toolSlot.list_accounts" as MessageKey, hintKey: "channels.config.toolSlot.list_accountsHint" as MessageKey, isPublish: false },
] as const;

let nextSecretRowId = 1;
export function makeSecretRow(key = "", value = ""): SecretRow {
  return { id: nextSecretRowId++, key, value, visible: false };
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function asToolMap(value: unknown): Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(value)) {
    if (typeof v === "string" && v.trim()) out[k] = v;
  }
  return out;
}

export function isHighRiskPlatform(platformCode: string | null | undefined, platforms: readonly Platform[]): boolean {
  if (!platformCode) return false;
  const entry = platforms.find((p) => p.code === platformCode);
  return entry ? entry.risk_level === "high" : platformCode === "xiaohongshu";
}

/** Drop content types that are disallowed for high-risk platforms or unsupported by the chosen platform. */
export function filterContentTypesForPlatform(
  contentTypes: readonly ContentType[],
  platformCode: string | null | undefined,
  platforms: readonly Platform[],
): ContentType[] {
  if (isHighRiskPlatform(platformCode, platforms)) return [];
  if (!platformCode) return [...contentTypes];
  const entry = platforms.find((p) => p.code === platformCode);
  if (!entry) return [...contentTypes];
  const supported = new Set(Object.keys(entry.content_types));
  return contentTypes.filter((ct) => supported.has(ct));
}

export function channelConfiguredPlatform(channel: Pick<Channel, "kind" | "config_public">): string | null {
  if (channel.kind === "api") return "x";
  if (channel.kind === "mcp") {
    const raw = channel.config_public?.platform;
    return typeof raw === "string" && raw.trim() ? raw.trim() : null;
  }
  return null;
}

export function initialMcpDraft(channel?: Channel): McpDraft {
  const cfg = channel?.config_public ?? {};
  const rawTransport = asString(cfg.transport).toLowerCase();
  const transport: McpTransport = rawTransport === "http" ? "http" : "stdio";
  const rawCts = asStringArray(cfg.content_types).filter((ct): ct is ContentType =>
    (CONTENT_TYPES as readonly string[]).includes(ct),
  );
  const timeoutVal = typeof cfg.timeout_s === "number" ? String(cfg.timeout_s) : "";
  const concVal = typeof cfg.max_concurrency === "number" ? String(cfg.max_concurrency) : "";
  return {
    transport,
    command: asString(cfg.command),
    args: asStringArray(cfg.args),
    cwd: asString(cfg.cwd),
    url: asString(cfg.url),
    allowPrivateNetwork: Boolean(cfg.allow_private_network),
    platform: asString(cfg.platform),
    contentTypes: rawCts,
    toolMap: asToolMap(cfg.tool_map),
    timeoutS: timeoutVal,
    maxConcurrency: concVal,
    protocolVersion: asString(cfg.protocol_version),
    acknowledgeStdioRisk: false,
    secretsMode: channel?.has_secrets ? "keep" : "replace",
    secretRows: [],
  };
}

export function initialApiDraft(channel?: Channel): ApiDraft {
  const cfg = channel?.config_public ?? {};
  const timeoutVal = typeof cfg.timeout_s === "number" ? String(cfg.timeout_s) : "";
  return {
    apiBaseUrl: asString(cfg.api_base_url),
    uploadBaseUrl: asString(cfg.upload_base_url),
    mediaUploadPath: asString(cfg.media_upload_path),
    allowPrivateNetwork: Boolean(cfg.allow_private_network),
    timeoutS: timeoutVal,
    secretsMode: channel?.has_secrets ? "keep" : "replace",
    secretRows: [],
  };
}

/** Build a stable JSON-comparable `config_public` object for an MCP channel. */
export function buildMcpConfigPublic(
  draft: McpDraft,
  platforms: readonly Platform[],
): { ok: true; config: Record<string, unknown> } | { ok: false; errorKey: MessageKey } {
  const config: Record<string, unknown> = { transport: draft.transport };
  if (draft.transport === "stdio") {
    const command = draft.command.trim();
    if (!command) return { ok: false, errorKey: "channels.config.commandRequired" };
    config.command = command;
    config.args = draft.args.filter((arg) => arg.length > 0);
    if (draft.cwd.trim()) config.cwd = draft.cwd.trim();
    config.allow_stdio = true;
  } else {
    const url = draft.url.trim();
    if (!url) return { ok: false, errorKey: "channels.config.urlRequired" };
    config.url = url;
    config.allow_private_network = draft.allowPrivateNetwork;
  }

  const highRisk = isHighRiskPlatform(draft.platform, platforms);
  if (draft.platform) config.platform = draft.platform;
  const allowedContentTypes = filterContentTypesForPlatform(draft.contentTypes, draft.platform, platforms);
  if (allowedContentTypes.length > 0) config.content_types = allowedContentTypes;

  const toolMap: Record<string, string> = {};
  for (const [key, value] of Object.entries(draft.toolMap)) {
    const k = key.trim();
    const v = value.trim();
    if (!k || !v) continue;
    if (highRisk && (k === "publish" || k.startsWith("publish:"))) continue;
    toolMap[k] = v;
  }
  config.tool_map = toolMap;

  if (draft.timeoutS.trim()) {
    const parsed = Number(draft.timeoutS.trim());
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 600) {
      return { ok: false, errorKey: "errors.INVALID_CHANNEL_CONFIG" };
    }
    config.timeout_s = parsed;
  }
  if (draft.maxConcurrency.trim()) {
    const parsed = Number(draft.maxConcurrency.trim());
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 2) {
      return { ok: false, errorKey: "errors.INVALID_CHANNEL_CONFIG" };
    }
    config.max_concurrency = parsed;
  }
  if (draft.protocolVersion.trim()) {
    config.protocol_version = draft.protocolVersion.trim();
  }

  return { ok: true, config };
}

export function buildApiConfigPublic(
  draft: ApiDraft,
): { ok: true; config: Record<string, unknown> } | { ok: false; errorKey: MessageKey } {
  const config: Record<string, unknown> = { platform: "x" };
  if (draft.apiBaseUrl.trim()) config.api_base_url = draft.apiBaseUrl.trim();
  if (draft.uploadBaseUrl.trim()) config.upload_base_url = draft.uploadBaseUrl.trim();
  if (draft.mediaUploadPath.trim()) config.media_upload_path = draft.mediaUploadPath.trim();
  if (draft.allowPrivateNetwork || draft.apiBaseUrl.trim() || draft.uploadBaseUrl.trim()) {
    config.allow_private_network = draft.allowPrivateNetwork;
  }
  if (draft.timeoutS.trim()) {
    const parsed = Number(draft.timeoutS.trim());
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 600) {
      return { ok: false, errorKey: "errors.INVALID_CHANNEL_CONFIG" };
    }
    config.timeout_s = parsed;
  }
  return { ok: true, config };
}

export function buildSecretsPayload(
  mode: SecretsMode,
  rows: readonly SecretRow[],
  scope: "env" | "headers" | "flat",
  hasExisting: boolean,
):
  | { ok: true; include: boolean; secrets: Record<string, unknown> | null }
  | { ok: false; errorKey: MessageKey } {
  if (mode === "keep") return { ok: true, include: false, secrets: null };
  if (mode === "clear") return { ok: true, include: hasExisting, secrets: {} };

  const nonEmpty = rows.filter((row) => row.key.trim() || row.value.trim());
  if (nonEmpty.length === 0) {
    if (hasExisting) return { ok: false, errorKey: "channels.config.secretsIncomplete" };
    return { ok: true, include: false, secrets: null };
  }
  const map: Record<string, string> = {};
  for (const row of nonEmpty) {
    const k = row.key.trim();
    const v = row.value.trim();
    if (!k || !v) return { ok: false, errorKey: "channels.config.secretsIncomplete" };
    if (scope === "headers" && k.toLowerCase() === "host") {
      return { ok: false, errorKey: "channels.config.secretsHostForbidden" };
    }
    map[k] = scope === "flat" ? v : row.value;
  }
  if (scope === "flat") return { ok: true, include: true, secrets: map };
  return { ok: true, include: true, secrets: { [scope]: map } };
}

function formatCommandPreview(command: string, args: readonly string[]): string {
  const parts = [command.trim(), ...args.filter((a) => a.length > 0)].filter(Boolean);
  return parts.map((part) => (/\s/.test(part) ? JSON.stringify(part) : part)).join(" ");
}

/** Shared admin toggle for marking an MCP or API channel as shared across all members. */
export function SharedChannelField({ value, onChange }: { value: boolean; onChange: (next: boolean) => void }) {
  const { t } = useI18n();
  return (
    <div className="flex flex-col gap-1 rounded-xl bg-background-secondary-default px-3 py-2.5 dark:bg-background-tertiary-default">
      <Switch isSelected={value} onChange={onChange}>
        {t("channels.config.sharedLabel")}
      </Switch>
      <p className="text-caption-1-regular text-text-tertiary">{t("channels.config.sharedHint")}</p>
    </div>
  );
}

/** Write-only secrets editor supporting masked key display and keep/replace/clear modes on edit. */
export function ChannelSecretsEditor({
  scope,
  hasExisting,
  existingKeys,
  mode,
  rows,
  onModeChange,
  onRowsChange,
}: {
  scope: "env" | "headers" | "flat";
  hasExisting: boolean;
  existingKeys: readonly string[];
  mode: SecretsMode;
  rows: readonly SecretRow[];
  onModeChange: (next: SecretsMode) => void;
  onRowsChange: (next: SecretRow[]) => void;
}) {
  const { t } = useI18n();
  const hintKey: MessageKey =
    scope === "env"
      ? "channels.config.secretsEnvHint"
      : scope === "headers"
        ? "channels.config.secretsHeadersHint"
        : "channels.config.secretsApiHint";
  const keyPlaceholder: MessageKey =
    scope === "env"
      ? "channels.config.secretsKeyPlaceholderEnv"
      : scope === "headers"
        ? "channels.config.secretsKeyPlaceholderHeader"
        : "channels.config.secretsKeyPlaceholderApi";

  function updateRow(id: number, patch: Partial<SecretRow>) {
    onRowsChange(rows.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  }

  return (
    <fieldset className="flex flex-col gap-3 rounded-2xl border border-separator-border p-3.5">
      <legend className="flex items-center gap-1.5 px-1 text-body-medium text-text-primary">
        <RiLockLine className="size-4 text-foreground-icon-secondary" aria-hidden />
        {t("channels.config.secretsTitle")}
      </legend>
      <p className="text-caption-1-regular text-text-tertiary">{t(hintKey)}</p>

      {hasExisting && (
        <div className="flex flex-col gap-2 rounded-xl bg-background-secondary-default p-2.5 dark:bg-background-tertiary-default">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-caption-1-medium text-text-secondary">
              {t("channels.config.secretsStored", { count: existingKeys.length || 1 })}
            </span>
            {existingKeys.map((name) => (
              <Chip key={name} variant="caption" color="soft" className="font-mono">
                {name}
              </Chip>
            ))}
          </div>
          <SegmentedControl
            aria-label={t("channels.config.secretsTitle")}
            selectedKeys={new Set([mode])}
            onSelectionChange={(keys) => {
              const first = [...keys][0];
              if (first === "keep" || first === "replace" || first === "clear") {
                onModeChange(first);
                if (first === "replace" && rows.length === 0) onRowsChange([makeSecretRow()]);
              }
            }}
          >
            <SegmentedControlItem id="keep">{t("channels.config.secretsModeKeep")}</SegmentedControlItem>
            <SegmentedControlItem id="replace">{t("channels.config.secretsModeReplace")}</SegmentedControlItem>
            <SegmentedControlItem id="clear">{t("channels.config.secretsModeClear")}</SegmentedControlItem>
          </SegmentedControl>
          {mode === "replace" && (
            <p className="text-caption-1-regular text-status-orange-text">{t("channels.config.secretsReplaceWarn")}</p>
          )}
          {mode === "clear" && (
            <p className="text-caption-1-regular text-status-orange-text">{t("channels.config.secretsClearWarn")}</p>
          )}
        </div>
      )}

      {mode === "replace" && (
        <div className="flex flex-col gap-2">
          {rows.map((row) => (
            <div key={row.id} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)_auto] items-start gap-2">
              <Input
                size="small"
                aria-label={t(keyPlaceholder)}
                placeholder={t(keyPlaceholder)}
                value={row.key}
                onChange={(value) => updateRow(row.id, { key: value })}
                inputDir="ltr"
              />
              <div className="flex items-start gap-1">
                <Input
                  size="small"
                  className="min-w-0 flex-1"
                  type={row.visible ? "text" : "password"}
                  aria-label={t("channels.config.secretsValuePlaceholder")}
                  placeholder={t("channels.config.secretsValuePlaceholder")}
                  value={row.value}
                  onChange={(value) => updateRow(row.id, { value })}
                  autoComplete="new-password"
                  inputDir="ltr"
                />
                <Button
                  type="button"
                  size="small"
                  variant="ghost"
                  iconOnly
                  leadingIcon={row.visible ? RiEyeOffLine : RiEyeLine}
                  aria-label={t(row.visible ? "accounts.credentials.hideSecret" : "accounts.credentials.showSecret")}
                  onClick={() => updateRow(row.id, { visible: !row.visible })}
                />
              </div>
              <Button
                type="button"
                size="small"
                variant="ghost"
                iconOnly
                leadingIcon={RiDeleteBinLine}
                aria-label={t("channels.config.secretsRemove")}
                onClick={() => onRowsChange(rows.filter((item) => item.id !== row.id))}
              />
            </div>
          ))}
          <div>
            <Button
              type="button"
              size="xs"
              variant="secondary"
              leadingIcon={RiAddLine}
              onClick={() => onRowsChange([...rows, makeSecretRow()])}
            >
              {t("channels.config.secretsAdd")}
            </Button>
          </div>
        </div>
      )}
    </fieldset>
  );
}

/** Complete MCP channel configuration editor shared by create wizard & edit modal. */
export function McpConfigFields({
  draft,
  onChange,
  platforms,
  hasExistingSecrets = false,
  existingSecretKeys = [],
  requireStdioAck = true,
}: {
  draft: McpDraft;
  onChange: (next: McpDraft) => void;
  platforms: readonly Platform[];
  hasExistingSecrets?: boolean;
  existingSecretKeys?: readonly string[];
  /** True on create, or on edit whenever stdio config/secrets are being modified. */
  requireStdioAck?: boolean;
}) {
  const { t, locale } = useI18n();
  const selectedPlatform = useMemo(
    () => platforms.find((p) => p.code === draft.platform),
    [platforms, draft.platform],
  );
  const highRisk = isHighRiskPlatform(draft.platform, platforms);
  const commandPreview = formatCommandPreview(draft.command, draft.args);
  const supportedTypes = selectedPlatform ? new Set(Object.keys(selectedPlatform.content_types)) : null;
  const hasPerTypeTool = CONTENT_TYPES.some((ct) => Boolean(draft.toolMap[`publish:${ct}`]));

  function patch(partial: Partial<McpDraft>) {
    onChange({ ...draft, ...partial });
  }

  function setTool(slot: string, value: string) {
    const next = { ...draft.toolMap };
    if (value) next[slot] = value;
    else delete next[slot];
    patch({ toolMap: next });
  }

  function toggleContentType(ct: ContentType, checked: boolean) {
    const next = checked
      ? draft.contentTypes.includes(ct)
        ? draft.contentTypes
        : [...draft.contentTypes, ct]
      : draft.contentTypes.filter((item) => item !== ct);
    patch({ contentTypes: next });
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <span className="text-body-medium text-text-primary">{t("channels.config.transportLabel")}</span>
          <SegmentedControl
            aria-label={t("channels.config.transportLabel")}
            selectedKeys={new Set([draft.transport])}
            onSelectionChange={(keys) => {
              const next = [...keys][0];
              if (next === "stdio" || next === "http") {
                patch({ transport: next, acknowledgeStdioRisk: false });
              }
            }}
          >
            <SegmentedControlItem id="stdio">{t("channels.config.transportStdio")}</SegmentedControlItem>
            <SegmentedControlItem id="http">{t("channels.config.transportHttp")}</SegmentedControlItem>
          </SegmentedControl>
        </div>

        <SelectField
          label={t("channels.config.platformLabel")}
          hint={t("channels.config.platformHint")}
          value={draft.platform || ANY_PLATFORM}
          onChange={(value) => {
            const nextPlatform = value === ANY_PLATFORM ? "" : value;
            patch({
              platform: nextPlatform,
              contentTypes: filterContentTypesForPlatform(draft.contentTypes, nextPlatform, platforms),
            });
          }}
          options={[
            { id: ANY_PLATFORM, label: t("channels.config.platformAny") },
            ...platforms.map((p) => ({
              id: p.code,
              label:
                p.risk_level === "high"
                  ? `${platformName(p, p.code, locale)} · ${t("publish.risk.high")}`
                  : platformName(p, p.code, locale),
            })),
          ]}
        />
      </div>

      {highRisk && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2.5 text-body-2-regular text-status-orange-text"
        >
          <RiShieldCheckLine className="mt-0.5 size-4 shrink-0" aria-hidden />
          <div className="flex flex-col gap-0.5">
            <span className="text-body-2-medium">{t("channels.config.highRiskTitle")}</span>
            <span>
              {t("channels.config.highRiskBody", {
                platform: platformName(selectedPlatform, draft.platform, locale),
              })}
            </span>
          </div>
        </div>
      )}

      {draft.transport === "stdio" ? (
        <div className="flex flex-col gap-3 rounded-2xl border border-separator-border p-3.5">
          <Input
            label={t("channels.config.commandLabel")}
            placeholder={t("channels.config.commandPlaceholder")}
            hint={t("channels.config.commandHint")}
            value={draft.command}
            onChange={(command) => patch({ command })}
            isRequired
            inputDir="ltr"
          />

          <div className="flex flex-col gap-2">
            <span className="text-body-medium text-text-primary">{t("channels.config.argsLabel")}</span>
            {draft.args.length === 0 ? (
              <p className="text-caption-1-regular text-text-tertiary">{t("channels.config.argsEmpty")}</p>
            ) : (
              <div className="flex flex-col gap-1.5">
                {draft.args.map((arg, index) => (
                  <div key={index} className="flex items-center gap-1.5">
                    <Input
                      size="small"
                      className="min-w-0 flex-1"
                      aria-label={t("channels.config.argsPlaceholder")}
                      placeholder={t("channels.config.argsPlaceholder")}
                      value={arg}
                      onChange={(value) =>
                        patch({ args: draft.args.map((item, i) => (i === index ? value : item)) })
                      }
                      inputDir="ltr"
                    />
                    <Button
                      type="button"
                      size="small"
                      variant="ghost"
                      iconOnly
                      leadingIcon={RiDeleteBinLine}
                      aria-label={t("channels.config.argsRemove", { index: index + 1 })}
                      onClick={() => patch({ args: draft.args.filter((_, i) => i !== index) })}
                    />
                  </div>
                ))}
              </div>
            )}
            <div>
              <Button
                type="button"
                size="xs"
                variant="secondary"
                leadingIcon={RiAddLine}
                onClick={() => patch({ args: [...draft.args, ""] })}
              >
                {t("channels.config.argsAdd")}
              </Button>
            </div>
          </div>

          <Input
            size="small"
            label={t("channels.config.cwdLabel")}
            placeholder={t("channels.config.cwdPlaceholder")}
            value={draft.cwd}
            onChange={(cwd) => patch({ cwd })}
            inputDir="ltr"
          />

          {commandPreview && (
            <div className="flex flex-col gap-1 rounded-xl bg-background-secondary-default px-3 py-2 dark:bg-background-tertiary-default">
              <span className="text-caption-1-medium text-text-secondary">
                {t("channels.config.stdioPreviewLabel")}
              </span>
              <code className="break-all font-mono text-caption-1-regular text-text-primary">{commandPreview}</code>
            </div>
          )}

          <div
            role="alert"
            className="flex flex-col gap-2.5 rounded-xl bg-status-orange-background p-3 text-status-orange-text"
          >
            <div className="flex items-start gap-2 text-body-2-regular">
              <RiAlertFill className="mt-0.5 size-4 shrink-0" aria-hidden />
              <div className="flex flex-col gap-0.5">
                <span className="text-body-2-medium">{t("channels.config.stdioRiskTitle")}</span>
                <span>{t("channels.config.stdioRiskBody")}</span>
              </div>
            </div>
            {requireStdioAck && (
              <div className="rounded-lg bg-background-primary-default px-3 py-2 text-text-primary dark:bg-background-secondary-default">
                <Checkbox
                  isSelected={draft.acknowledgeStdioRisk}
                  onChange={(acknowledgeStdioRisk) => patch({ acknowledgeStdioRisk })}
                >
                  <span className="text-body-2-medium">{t("channels.config.stdioRiskAck")}</span>
                </Checkbox>
              </div>
            )}
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-3 rounded-2xl border border-separator-border p-3.5">
          <Input
            label={t("channels.config.urlLabel")}
            type="url"
            placeholder={t("channels.config.urlPlaceholder")}
            value={draft.url}
            onChange={(url) => patch({ url })}
            isRequired
            inputDir="ltr"
          />
          <div className="flex flex-col gap-1.5 rounded-xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default">
            <Switch
              isSelected={draft.allowPrivateNetwork}
              onChange={(allowPrivateNetwork) => patch({ allowPrivateNetwork })}
            >
              {t("channels.config.allowPrivateLabel")}
            </Switch>
            <p
              className={cx(
                "text-caption-1-regular",
                draft.allowPrivateNetwork ? "text-status-orange-text" : "text-text-tertiary",
              )}
            >
              {t("channels.config.allowPrivateWarning")}
            </p>
          </div>
          {requireStdioAck && (
            <div className="rounded-xl bg-status-orange-background px-3 py-2 text-status-orange-text">
              <Checkbox
                isSelected={draft.acknowledgeStdioRisk}
                onChange={(acknowledgeStdioRisk) => patch({ acknowledgeStdioRisk })}
              >
                <span className="text-body-2-medium text-status-orange-text">{t("channels.config.stdioRiskAck")}</span>
              </Checkbox>
            </div>
          )}
        </div>
      )}

      <fieldset className="flex flex-col gap-2 rounded-2xl border border-separator-border p-3.5">
        <legend className="px-1 text-body-medium text-text-primary">{t("channels.config.contentTypesLabel")}</legend>
        <div className="flex flex-wrap gap-4">
          {CONTENT_TYPES.map((ct) => {
            const unsupported = supportedTypes !== null && !supportedTypes.has(ct);
            return (
              <Checkbox
                key={ct}
                isSelected={!highRisk && !unsupported && draft.contentTypes.includes(ct)}
                isDisabled={highRisk || unsupported}
                onChange={(checked) => toggleContentType(ct, checked)}
              >
                {t(`contentType.${ct}`)}
              </Checkbox>
            );
          })}
        </div>
        <p className="text-caption-1-regular text-text-tertiary">{t("channels.config.contentTypesHint")}</p>
      </fieldset>

      <fieldset className="flex flex-col gap-3 rounded-2xl border border-separator-border p-3.5">
        <legend className="px-1 text-body-medium text-text-primary">{t("channels.config.toolMapTitle")}</legend>
        <p className="text-caption-1-regular text-text-tertiary">{t("channels.config.toolMapHint")}</p>
        <div className="grid gap-3 sm:grid-cols-2">
          {CORE_TOOL_SLOTS.map((slot) => {
            const disabled = highRisk && slot.isPublish;
            return (
              <Input
                key={slot.key}
                size="small"
                label={t(slot.labelKey)}
                hint={disabled ? t("channels.config.toolSlot.publishDisabledHighRisk") : t(slot.hintKey)}
                placeholder={t("channels.config.toolPlaceholder")}
                value={disabled ? "" : (draft.toolMap[slot.key] ?? "")}
                onChange={(value) => setTool(slot.key, value)}
                isDisabled={disabled}
                inputDir="ltr"
              />
            );
          })}
        </div>
        {!highRisk && (
          <details open={hasPerTypeTool} className="group">
            <summary className="cursor-pointer text-caption-1-medium text-text-secondary outline-none hover:text-text-primary">
              {t("channels.config.moreToolMaps")}
            </summary>
            <div className="mt-2.5 grid gap-3 sm:grid-cols-3">
              {CONTENT_TYPES.map((ct) => (
                <Input
                  key={ct}
                  size="small"
                  label={t("channels.config.toolSlotPublishType", { type: t(`contentType.${ct}`), code: ct })}
                  placeholder={t("channels.config.toolPlaceholder")}
                  value={draft.toolMap[`publish:${ct}`] ?? ""}
                  onChange={(value) => setTool(`publish:${ct}`, value)}
                  inputDir="ltr"
                />
              ))}
            </div>
          </details>
        )}
      </fieldset>

      <ChannelSecretsEditor
        scope={draft.transport === "stdio" ? "env" : "headers"}
        hasExisting={hasExistingSecrets}
        existingKeys={existingSecretKeys}
        mode={draft.secretsMode}
        rows={draft.secretRows}
        onModeChange={(secretsMode) => patch({ secretsMode })}
        onRowsChange={(secretRows) => patch({ secretRows })}
      />

      <div className="grid gap-3 sm:grid-cols-2">
        <Input
          size="small"
          type="number"
          inputMode="numeric"
          label={t("channels.config.timeoutLabel")}
          value={draft.timeoutS}
          onChange={(timeoutS) => patch({ timeoutS })}
          inputDir="ltr"
        />
        <Input
          size="small"
          type="number"
          inputMode="numeric"
          label={t("channels.config.concurrencyLabel")}
          value={draft.maxConcurrency}
          onChange={(maxConcurrency) => patch({ maxConcurrency })}
          inputDir="ltr"
        />
      </div>
    </div>
  );
}

/** X Official API channel configuration editor shared by create wizard & edit modal. */
export function ApiConfigFields({
  draft,
  onChange,
  hasExistingSecrets = false,
  existingSecretKeys = [],
}: {
  draft: ApiDraft;
  onChange: (next: ApiDraft) => void;
  hasExistingSecrets?: boolean;
  existingSecretKeys?: readonly string[];
}) {
  const { t } = useI18n();
  const hasAdvanced = Boolean(draft.apiBaseUrl || draft.uploadBaseUrl || draft.allowPrivateNetwork || draft.timeoutS);

  function patch(partial: Partial<ApiDraft>) {
    onChange({ ...draft, ...partial });
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="rounded-xl bg-status-blue-background px-3 py-2.5 text-body-2-regular text-status-blue-text">
        {t("channels.config.apiPlatformNote")}
      </p>

      <details open={hasAdvanced} className="rounded-2xl border border-separator-border p-3.5">
        <summary className="cursor-pointer text-body-medium text-text-primary outline-none">
          {t("channels.config.apiAdvancedTitle")}
        </summary>
        <div className="mt-3 flex flex-col gap-3">
          <Input
            size="small"
            type="url"
            label={t("channels.config.apiBaseUrlLabel")}
            placeholder={t("channels.config.apiBaseUrlPlaceholder")}
            value={draft.apiBaseUrl}
            onChange={(apiBaseUrl) => patch({ apiBaseUrl })}
            inputDir="ltr"
          />
          <Input
            size="small"
            type="url"
            label={t("channels.config.uploadBaseUrlLabel")}
            placeholder={t("channels.config.uploadBaseUrlPlaceholder")}
            value={draft.uploadBaseUrl}
            onChange={(uploadBaseUrl) => patch({ uploadBaseUrl })}
            inputDir="ltr"
          />
          <div className="flex flex-col gap-1.5 rounded-xl bg-background-secondary-default p-3 dark:bg-background-tertiary-default">
            <Switch
              isSelected={draft.allowPrivateNetwork}
              onChange={(allowPrivateNetwork) => patch({ allowPrivateNetwork })}
            >
              {t("channels.config.allowPrivateLabel")}
            </Switch>
            <p
              className={cx(
                "text-caption-1-regular",
                draft.allowPrivateNetwork ? "text-status-orange-text" : "text-text-tertiary",
              )}
            >
              {t("channels.config.apiAllowPrivateWarning")}
            </p>
          </div>
          <Input
            size="small"
            type="number"
            inputMode="numeric"
            label={t("channels.config.timeoutLabel")}
            value={draft.timeoutS}
            onChange={(timeoutS) => patch({ timeoutS })}
            inputDir="ltr"
          />
        </div>
      </details>

      <ChannelSecretsEditor
        scope="flat"
        hasExisting={hasExistingSecrets}
        existingKeys={existingSecretKeys}
        mode={draft.secretsMode}
        rows={draft.secretRows}
        onModeChange={(secretsMode) => patch({ secretsMode })}
        onRowsChange={(secretRows) => patch({ secretRows })}
      />
    </div>
  );
}
