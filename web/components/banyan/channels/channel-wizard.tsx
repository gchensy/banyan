"use client";

import { RiArrowRightLine, RiCheckboxCircleLine, RiPlugLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { RadioGroup } from "react-aria-components";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { RadioCard } from "@/components/base/radio/radio-card";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  type Account,
  type AccountChannel,
  type Channel,
  type ChannelCreated,
  type Platform,
  type Role,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import {
  AccountBinder,
  buildInitialBindPrefs,
  saveChannelBindings,
  type AccountBindPref,
} from "./bind-accounts-modal";
import { ChannelCheckPanel } from "./channel-check-modal";
import {
  ApiConfigFields,
  buildApiConfigPublic,
  buildMcpConfigPublic,
  buildSecretsPayload,
  initialApiDraft,
  initialMcpDraft,
  McpConfigFields,
  SharedChannelField,
  type ApiDraft,
  type McpDraft,
} from "./channel-config-fields";
import { PairingPanel } from "./pairing-panel";

type Step = 1 | 2 | 3;
type CreatableKind = "extension" | "mcp" | "api";

/**
 * Three-step channel creation wizard (docs/10 §4, docs/03 §8, docs/08 §5):
 *   1. Choose type (`extension` for all members; `mcp` & `api` for admins only) and fill config
 *   2. Pair extension (`extension`) OR test connection & discover tools/accounts (`mcp` / `api`)
 *   3. Bind local accounts with default publish / collect flags
 */
export function CreateChannelModal({
  role,
  accounts,
  platforms,
  linksByAccount,
  linksByChannel,
  onClose,
}: {
  role: Role;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  linksByChannel: ReadonlyMap<string, readonly AccountChannel[]>;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const isAdmin = role === "admin";

  const [step, setStep] = useState<Step>(1);
  const [kind, setKind] = useState<CreatableKind>("extension");
  const [name, setName] = useState("");
  const [isShared, setIsShared] = useState(false);
  const [mcpDraft, setMcpDraft] = useState<McpDraft>(() => initialMcpDraft());
  const [apiDraft, setApiDraft] = useState<ApiDraft>(() => initialApiDraft());

  const [created, setCreated] = useState<ChannelCreated | null>(null);
  const [liveChannel, setLiveChannel] = useState<Channel | null>(null);
  const [pairedChannel, setPairedChannel] = useState<Channel | null>(null);
  const [selectedAccounts, setSelectedAccounts] = useState<Set<string>>(() => new Set());
  const [bindPrefs, setBindPrefs] = useState<Record<string, AccountBindPref>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const accountsById = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const activeChannel = liveChannel ?? created?.channel ?? null;
  const activeChannelLinks = useMemo(
    () => (activeChannel ? (linksByChannel.get(activeChannel.id) ?? []) : []),
    [activeChannel, linksByChannel],
  );

  const stdioMissingAck = kind === "mcp" && mcpDraft.transport === "stdio" && !mcpDraft.acknowledgeStdioRisk;

  async function createChannel(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setError(t("channels.wizard.nameRequired"));
      return;
    }

    const body: Record<string, unknown> = {
      kind,
      name: name.trim(),
    };

    if (kind === "mcp") {
      if (mcpDraft.transport === "stdio" && !mcpDraft.acknowledgeStdioRisk) {
        setError(t("channels.config.stdioRiskRequired"));
        return;
      }
      const cfgResult = buildMcpConfigPublic(mcpDraft, platforms);
      if (!cfgResult.ok) {
        setError(t(cfgResult.errorKey));
        return;
      }
      const secResult = buildSecretsPayload(
        mcpDraft.secretsMode,
        mcpDraft.secretRows,
        mcpDraft.transport === "stdio" ? "env" : "headers",
        false,
      );
      if (!secResult.ok) {
        setError(t(secResult.errorKey));
        return;
      }
      body.is_shared = isShared;
      body.config_public = cfgResult.config;
      if (secResult.include && secResult.secrets) body.config_secrets = secResult.secrets;
      body.acknowledge_stdio_risk = mcpDraft.transport === "stdio" && mcpDraft.acknowledgeStdioRisk;
    } else if (kind === "api") {
      const cfgResult = buildApiConfigPublic(apiDraft);
      if (!cfgResult.ok) {
        setError(t(cfgResult.errorKey));
        return;
      }
      const secResult = buildSecretsPayload(apiDraft.secretsMode, apiDraft.secretRows, "flat", false);
      if (!secResult.ok) {
        setError(t(secResult.errorKey));
        return;
      }
      body.is_shared = isShared;
      body.config_public = cfgResult.config;
      if (secResult.include && secResult.secrets) body.config_secrets = secResult.secrets;
    }

    setBusy(true);
    setError(null);
    try {
      const result = await api<ChannelCreated>("/channels", {
        method: "POST",
        body,
      });
      setCreated(result);
      setLiveChannel(result.channel);
      setBindPrefs(buildInitialBindPrefs(result.channel, accounts, platforms, linksByAccount));
      await client.invalidateQueries({ queryKey: keys.channels });
      setStep(2);
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  function advanceToBind() {
    if (!activeChannel) return;
    setError(null);
    const existingIds = new Set(activeChannelLinks.map((l) => l.account_id));
    setSelectedAccounts(existingIds);
    setBindPrefs(buildInitialBindPrefs(activeChannel, accounts, platforms, linksByAccount));
    setStep(3);
  }

  async function finishBinding(event: FormEvent) {
    event.preventDefault();
    if (!activeChannel) return;
    const existingMap = new Map(activeChannelLinks.map((l) => [l.account_id, l]));
    if (selectedAccounts.size === 0 && existingMap.size === 0) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await saveChannelBindings({
        channel: activeChannel,
        selected: selectedAccounts,
        prefs: bindPrefs,
        existingLinks: existingMap,
        accountsById,
        platforms,
      });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      await client.invalidateQueries({ queryKey: keys.channels });
      notify(t("channels.bound.linked", { channel: activeChannel.name }));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const steps: readonly { id: Step; label: string }[] = [
    { id: 1, label: t("channels.wizard.step1") },
    { id: 2, label: t(kind === "extension" ? "channels.wizard.step2" : "channels.wizard.step2Check") },
    { id: 3, label: t("channels.wizard.step3") },
  ];

  const namePlaceholder =
    kind === "mcp"
      ? t("channels.wizard.namePlaceholderMcp")
      : kind === "api"
        ? t("channels.wizard.namePlaceholderApi")
        : t("channels.wizard.namePlaceholder");

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("channels.wizard.title")}
      description={t("channels.wizard.description")}
      dismissable={step !== 2 || kind !== "extension" || Boolean(pairedChannel)}
      size={kind === "extension" ? "wide" : "xl"}
    >
      <ol className="flex flex-wrap gap-2">
        {steps.map((item) => (
          <li
            key={item.id}
            aria-current={step === item.id ? "step" : undefined}
            className={cx(
              "rounded-lg px-2.5 py-1 text-caption-1-medium",
              step === item.id
                ? "bg-status-blue-background text-status-blue-text"
                : step > item.id
                  ? "bg-status-lime-background text-status-lime-text"
                  : "bg-background-secondary-default text-text-tertiary dark:bg-background-tertiary-default",
            )}
          >
            {item.label}
          </li>
        ))}
      </ol>

      {step === 1 && (
        <form onSubmit={createChannel} className="flex flex-col gap-5" noValidate>
          <RadioGroup
            aria-label={t("channels.wizard.kindLabel")}
            value={kind}
            onChange={(value) => {
              if (value === "extension" || (isAdmin && (value === "mcp" || value === "api"))) {
                setKind(value);
                setError(null);
              }
            }}
            className="flex flex-col gap-2"
          >
            <span className="text-body-medium text-text-primary">{t("channels.wizard.kindLabel")}</span>
            <RadioCard
              value="extension"
              title={t("channels.wizard.extensionTitle")}
              description={t("channels.wizard.extensionDesc")}
            />
            <RadioCard
              value="mcp"
              isDisabled={!isAdmin}
              title={t("channels.wizard.mcpTitle")}
              description={t(isAdmin ? "channels.wizard.mcpDescAdmin" : "channels.wizard.mcpDescMember")}
            />
            <RadioCard
              value="api"
              isDisabled={!isAdmin}
              title={t("channels.wizard.apiTitle")}
              description={t(isAdmin ? "channels.wizard.apiDescAdmin" : "channels.wizard.apiDescMember")}
            />
          </RadioGroup>

          <Input
            label={t("channels.wizard.nameLabel")}
            placeholder={namePlaceholder}
            hint={t("channels.wizard.nameHint")}
            value={name}
            onChange={setName}
            maxLength={120}
            isRequired
            autoFocus
          />

          {kind !== "extension" && <SharedChannelField value={isShared} onChange={setIsShared} />}

          {kind === "mcp" && (
            <McpConfigFields
              draft={mcpDraft}
              onChange={setMcpDraft}
              platforms={platforms}
              requireStdioAck={mcpDraft.transport === "stdio"}
            />
          )}

          {kind === "api" && <ApiConfigFields draft={apiDraft} onChange={setApiDraft} />}

          <FormError message={error} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" leadingIcon={RiPlugLine} disabled={busy || stdioMissingAck}>
              {busy
                ? t("channels.wizard.creating")
                : t(kind === "extension" ? "channels.wizard.createNext" : "channels.wizard.createMcpApiNext")}
            </Button>
          </div>
        </form>
      )}

      {step === 2 && created && activeChannel && (
        <div className="flex flex-col gap-5">
          {kind === "extension" ? (
            <PairingPanel
              channel={activeChannel}
              initialPairing={created.pairing}
              onPaired={(ch) => setPairedChannel(ch)}
            />
          ) : (
            <ChannelCheckPanel
              channel={activeChannel}
              accounts={accounts}
              platforms={platforms}
              boundLinks={activeChannelLinks}
              autoRun
              onChannelUpdated={setLiveChannel}
            />
          )}
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              variant={kind === "extension" ? (pairedChannel ? "primary" : "secondary") : "primary"}
              trailingIcon={RiArrowRightLine}
              onClick={advanceToBind}
            >
              {kind === "extension"
                ? pairedChannel
                  ? t("channels.wizard.nextBind")
                  : t("channels.wizard.skipPair")
                : t("channels.wizard.nextBind")}
            </Button>
          </div>
        </div>
      )}

      {step === 3 && activeChannel && (
        <form onSubmit={finishBinding} className="flex flex-col gap-5">
          <AccountBinder
            channel={activeChannel}
            accounts={accounts}
            platforms={platforms}
            linksByAccount={linksByAccount}
            selected={selectedAccounts}
            prefs={bindPrefs}
            onChange={setSelectedAccounts}
            onPrefsChange={setBindPrefs}
            onNavigate={onClose}
          />
          <FormError message={error} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={onClose}>
              {t("channels.wizard.finish")}
            </Button>
            {(selectedAccounts.size > 0 || activeChannelLinks.length > 0) && (
              <Button type="submit" leadingIcon={RiCheckboxCircleLine} disabled={busy}>
                {busy ? t("channels.bind.saving") : t("channels.bind.save")}
              </Button>
            )}
          </div>
        </form>
      )}
    </Modal>
  );
}
