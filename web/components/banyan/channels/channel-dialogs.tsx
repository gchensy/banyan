"use client";

import { RiAlertLine, RiDeleteBinLine, RiPauseCircleLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Switch } from "@/components/base/switch/switch";
import { api, ApiError, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, type Channel } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { PairingPanel } from "./pairing-panel";

/** Standalone modal to generate / regenerate a one-time pairing code for an extension channel. */
export function PairingModal({ channel, onClose }: { channel: Channel; onClose: () => void }) {
  const { t } = useI18n();
  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("channels.pairing.title", { name: channel.name })}
      description={t("channels.pairing.description")}
      wide
    >
      <PairingPanel channel={channel} autoGenerate />
      <div className="flex justify-end">
        <Button onClick={onClose}>{t("common.close")}</Button>
      </div>
    </Modal>
  );
}

/** Rename or enable/disable a manageable channel (`PATCH /channels/{id}`). */
export function EditChannelModal({ channel, onClose }: { channel: Channel; onClose: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [name, setName] = useState(channel.name);
  const [enabled, setEnabled] = useState(channel.enabled);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setError(t("channels.edit.nameRequired"));
      return;
    }
    const body: { name?: string; enabled?: boolean } = {};
    if (trimmed !== channel.name) body.name = trimmed;
    if (enabled !== channel.enabled) body.enabled = enabled;
    if (Object.keys(body).length === 0) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api(`/channels/${encodeURIComponent(channel.id)}`, { method: "PATCH", body });
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(t("channels.edit.saved"));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} title={t("channels.edit.title")}>
      <form onSubmit={submit} className="flex flex-col gap-5" noValidate>
        <Input
          label={t("channels.edit.nameLabel")}
          value={name}
          onChange={setName}
          maxLength={120}
          isRequired
          autoFocus
        />
        <div className="flex flex-col gap-2">
          <Switch isSelected={enabled} onChange={setEnabled}>
            {t("channels.edit.enabledLabel")}
          </Switch>
          {!enabled && (
            <p className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2 text-caption-1-regular text-status-orange-text">
              <RiAlertLine className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>{t("channels.edit.disableWarning")}</span>
            </p>
          )}
        </div>
        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" disabled={busy}>
            {busy ? t("common.saving") : t("common.save")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/**
 * Delete confirmation for a channel (`DELETE /channels/{id}`). If the backend answers
 * `409 CHANNEL_IN_USE` (publish targets point to it), explains why and offers switching it off instead.
 */
export function DeleteChannelModal({ channel, onClose }: { channel: Channel; onClose: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inUse, setInUse] = useState(false);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await api(`/channels/${encodeURIComponent(channel.id)}`, { method: "DELETE" });
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(t("channels.delete.deleted"));
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.code === "CHANNEL_IN_USE") {
        setInUse(true);
      }
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  async function switchOff() {
    setBusy(true);
    setError(null);
    try {
      await api(`/channels/${encodeURIComponent(channel.id)}`, {
        method: "PATCH",
        body: { enabled: false },
      });
      await client.invalidateQueries({ queryKey: keys.channels });
      await client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      notify(t("channels.delete.switchedOff"));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("channels.delete.title", { name: channel.name })}
      description={t("channels.delete.body")}
    >
      <FormError message={error} />
      {inUse && (
        <p className="rounded-xl bg-status-yellow-background px-3 py-2 text-body-2-regular text-status-yellow-text">
          {t("channels.delete.inUseNote")}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          {t("common.cancel")}
        </Button>
        {inUse && channel.enabled ? (
          <Button leadingIcon={RiPauseCircleLine} disabled={busy} onClick={() => void switchOff()}>
            {t("channels.actions.switchOffInstead")}
          </Button>
        ) : !inUse ? (
          <Button variant="danger" leadingIcon={RiDeleteBinLine} disabled={busy} onClick={() => void remove()}>
            {t("common.delete")}
          </Button>
        ) : null}
      </div>
    </Modal>
  );
}
