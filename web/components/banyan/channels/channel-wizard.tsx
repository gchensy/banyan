"use client";

import { RiArrowRightLine, RiCheckboxCircleLine, RiPlugLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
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
import { AccountBinder, linkAccountIds } from "./bind-accounts-modal";
import { PairingPanel } from "./pairing-panel";

type Step = 1 | 2 | 3;

/**
 * Three-step channel creation wizard (docs/10 §4, docs/03 §8):
 *   1. Choose channel type & name (any member creates private browser-extension channels; MCP/API remain admin-only)
 *   2. Show Banyan URL + one-time 15-minute pairing code and wait for the extension to connect
 *   3. Bind local accounts to the new channel
 */
export function CreateChannelModal({
  role,
  accounts,
  platforms,
  linksByAccount,
  onClose,
}: {
  role: Role;
  accounts: readonly Account[];
  platforms: readonly Platform[];
  linksByAccount: ReadonlyMap<string, readonly AccountChannel[]>;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const isAdmin = role === "admin";
  const [step, setStep] = useState<Step>(1);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<ChannelCreated | null>(null);
  const [pairedChannel, setPairedChannel] = useState<Channel | null>(null);
  const [selectedAccounts, setSelectedAccounts] = useState<Set<string>>(() => new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function createChannel(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setError(t("channels.wizard.nameRequired"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await api<ChannelCreated>("/channels", {
        method: "POST",
        body: { kind: "extension", name: name.trim() },
      });
      setCreated(result);
      await client.invalidateQueries({ queryKey: keys.channels });
      setStep(2);
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  async function finishBinding(event: FormEvent) {
    event.preventDefault();
    if (!created) return;
    if (selectedAccounts.size === 0) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await linkAccountIds(created.channel.id, [...selectedAccounts]);
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      await client.invalidateQueries({ queryKey: keys.channels });
      notify(t("channels.bound.linked", { channel: created.channel.name }));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const steps: readonly { id: Step; label: string }[] = [
    { id: 1, label: t("channels.wizard.step1") },
    { id: 2, label: t("channels.wizard.step2") },
    { id: 3, label: t("channels.wizard.step3") },
  ];

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("channels.wizard.title")}
      description={t("channels.wizard.description")}
      dismissable={step !== 2 || Boolean(pairedChannel)}
      wide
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
            value="extension"
            onChange={() => {}}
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
              isDisabled
              title={t("channels.wizard.mcpTitle")}
              description={t(isAdmin ? "channels.wizard.mcpDescAdmin" : "channels.wizard.mcpDescMember")}
            />
            <RadioCard
              value="api"
              isDisabled
              title={t("channels.wizard.apiTitle")}
              description={t(isAdmin ? "channels.wizard.apiDescAdmin" : "channels.wizard.apiDescMember")}
            />
          </RadioGroup>

          <Input
            label={t("channels.wizard.nameLabel")}
            placeholder={t("channels.wizard.namePlaceholder")}
            hint={t("channels.wizard.nameHint")}
            value={name}
            onChange={setName}
            maxLength={120}
            isRequired
            autoFocus
          />

          <FormError message={error} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" leadingIcon={RiPlugLine} disabled={busy}>
              {busy ? t("channels.wizard.creating") : t("channels.wizard.createNext")}
            </Button>
          </div>
        </form>
      )}

      {step === 2 && created && (
        <div className="flex flex-col gap-5">
          <PairingPanel
            channel={created.channel}
            initialPairing={created.pairing}
            onPaired={(ch) => setPairedChannel(ch)}
          />
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              variant={pairedChannel ? "primary" : "secondary"}
              trailingIcon={RiArrowRightLine}
              onClick={() => {
                setError(null);
                setStep(3);
              }}
            >
              {pairedChannel ? t("channels.wizard.nextBind") : t("channels.wizard.skipPair")}
            </Button>
          </div>
        </div>
      )}

      {step === 3 && created && (
        <form onSubmit={finishBinding} className="flex flex-col gap-5">
          <AccountBinder
            accounts={accounts}
            platforms={platforms}
            linksByAccount={linksByAccount}
            channelId={created.channel.id}
            selected={selectedAccounts}
            onChange={setSelectedAccounts}
            onNavigate={onClose}
          />
          <FormError message={error} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" type="button" onClick={onClose}>
              {t("channels.wizard.finish")}
            </Button>
            {selectedAccounts.size > 0 && (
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
