"use client";

import { RiAddLine, RiCheckLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { Switch } from "@/components/base/switch/switch";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  WEBHOOK_EVENTS,
  type Webhook,
  type WebhookCreated,
  type WebhookEvent,
} from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import {
  MAX_WEBHOOK_NAME,
  MAX_WEBHOOK_SECRET,
  MAX_WEBHOOK_URL,
  MIN_WEBHOOK_SECRET,
  WEBHOOK_EVENT_META,
  webhookErrorMessage,
} from "./labels";

const DEFAULT_CREATE_EVENTS: readonly WebhookEvent[] = [
  "publish.ready",
  "publish.success",
  "publish.failed",
  "publish.unknown",
];

/**
 * Create (`POST /api/v1/webhooks`) or edit (`PATCH /api/v1/webhooks/{id}`) a webhook.
 * In edit mode, only modified fields are sent so renaming or toggling events does not trigger an
 * unnecessary outbound DNS check for an unchanged URL.
 */
export function WebhookFormModal({
  webhook = null,
  onClose,
  onCreated,
}: {
  webhook?: Webhook | null;
  onClose: () => void;
  onCreated?: (result: WebhookCreated) => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const isEdit = webhook !== null;

  const [name, setName] = useState(webhook?.name ?? "");
  const [url, setUrl] = useState(webhook?.url ?? "");
  const [events, setEvents] = useState<Set<WebhookEvent>>(
    () => new Set<WebhookEvent>(webhook ? webhook.events : DEFAULT_CREATE_EVENTS),
  );
  const [enabled, setEnabled] = useState(webhook?.enabled ?? true);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function toggleEvent(event: WebhookEvent, selected: boolean) {
    setEvents((previous) => {
      const next = new Set(previous);
      if (selected) next.add(event);
      else next.delete(event);
      return next;
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const trimmedName = name.trim();
    const trimmedUrl = url.trim();
    if (!trimmedName) {
      setError(t("webhooks.form.nameRequired"));
      return;
    }
    if (trimmedName.length > MAX_WEBHOOK_NAME) {
      setError(t("webhooks.form.nameTooLong", { max: MAX_WEBHOOK_NAME }));
      return;
    }
    if (!trimmedUrl) {
      setError(t("webhooks.form.urlRequired"));
      return;
    }
    if (!/^https?:\/\//i.test(trimmedUrl)) {
      setError(t("webhooks.form.urlProtocol"));
      return;
    }
    const orderedEvents = WEBHOOK_EVENTS.filter((item) => events.has(item));
    if (orderedEvents.length === 0) {
      setError(t("webhooks.form.eventsRequired"));
      return;
    }
    if (!isEdit && secret.length > 0) {
      if (!secret.trim() || secret.length < MIN_WEBHOOK_SECRET || secret.length > MAX_WEBHOOK_SECRET) {
        setError(t("webhooks.form.secretLength", { min: MIN_WEBHOOK_SECRET, max: MAX_WEBHOOK_SECRET }));
        return;
      }
    }

    setBusy(true);
    setError(null);
    try {
      if (isEdit && webhook) {
        const body: Record<string, unknown> = {};
        if (trimmedName !== webhook.name) body.name = trimmedName;
        if (trimmedUrl !== webhook.url) body.url = trimmedUrl;
        const originalEvents = new Set(webhook.events);
        const eventsChanged =
          orderedEvents.length !== originalEvents.size || orderedEvents.some((item) => !originalEvents.has(item));
        if (eventsChanged) body.events = orderedEvents;
        if (enabled !== webhook.enabled) body.enabled = enabled;

        if (Object.keys(body).length === 0) {
          onClose();
          return;
        }
        await api<Webhook>(`/webhooks/${encodeURIComponent(webhook.id)}`, {
          method: "PATCH",
          body,
        });
        await client.invalidateQueries({ queryKey: keys.webhooksAll });
        notify(t("webhooks.form.saved"));
        onClose();
      } else {
        const body: Record<string, unknown> = {
          name: trimmedName,
          url: trimmedUrl,
          events: orderedEvents,
          enabled,
        };
        if (secret.length > 0) {
          body.secret = secret;
        }
        const created = await api<WebhookCreated>("/webhooks", {
          method: "POST",
          body,
        });
        await client.invalidateQueries({ queryKey: keys.webhooksAll });
        if (onCreated) onCreated(created);
        else onClose();
      }
    } catch (err) {
      setError(webhookErrorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t(isEdit ? "webhooks.form.editTitle" : "webhooks.form.createTitle")}
      description={t(isEdit ? "webhooks.form.editDescription" : "webhooks.form.createDescription")}
      wide
    >
      <form onSubmit={submit} className="flex flex-col gap-5" noValidate>
        <Input
          label={t("webhooks.form.name")}
          placeholder={t("webhooks.form.namePlaceholder")}
          value={name}
          onChange={(value) => {
            setName(value);
            if (error) setError(null);
          }}
          maxLength={MAX_WEBHOOK_NAME}
          isRequired
          autoFocus
        />

        <Input
          label={t("webhooks.form.url")}
          hint={t("webhooks.form.urlHint")}
          placeholder={t("common.urlPlaceholder")}
          type="url"
          value={url}
          onChange={(value) => {
            setUrl(value);
            if (error) setError(null);
          }}
          maxLength={MAX_WEBHOOK_URL}
          isRequired
        />

        <fieldset className="flex flex-col gap-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <legend className="text-body-medium text-text-primary">{t("webhooks.form.events")}</legend>
            <div className="flex items-center gap-1">
              <Button
                type="button"
                variant="ghost"
                size="xs"
                onClick={() => setEvents(new Set(WEBHOOK_EVENTS))}
              >
                {t("webhooks.form.selectAll")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="xs"
                onClick={() => setEvents(new Set())}
              >
                {t("webhooks.form.clearAll")}
              </Button>
            </div>
          </div>

          <div className="flex flex-col gap-2.5 rounded-2xl bg-background-secondary-default p-3.5 dark:bg-background-tertiary-default">
            {WEBHOOK_EVENTS.map((ev) => {
              const meta = WEBHOOK_EVENT_META[ev];
              return (
                <Checkbox
                  key={ev}
                  isSelected={events.has(ev)}
                  onChange={(selected) => {
                    toggleEvent(ev, selected);
                    if (error) setError(null);
                  }}
                  className="items-start"
                >
                  <span className="flex flex-col gap-0.5">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <span className="text-body-2-medium text-text-primary">{t(meta.label)}</span>
                      <code className="font-mono text-caption-1-regular text-text-tertiary" dir="ltr">
                        {ev}
                      </code>
                    </span>
                    <span className="text-caption-1-regular text-text-tertiary">{t(meta.description)}</span>
                  </span>
                </Checkbox>
              );
            })}
          </div>
          <span className="text-caption-1-regular text-text-tertiary">{t("webhooks.form.eventsHint")}</span>
        </fieldset>

        {!isEdit && (
          <Input
            label={t("webhooks.form.secret")}
            hint={t("webhooks.form.secretHint")}
            placeholder={t("webhooks.form.secretPlaceholder")}
            type="password"
            autoComplete="new-password"
            inputDir="ltr"
            value={secret}
            onChange={(value) => {
              setSecret(value);
              if (error) setError(null);
            }}
            maxLength={MAX_WEBHOOK_SECRET}
          />
        )}

        <Switch isSelected={enabled} onChange={setEnabled}>
          {t(isEdit ? "webhooks.form.enabledEdit" : "webhooks.form.enabled")}
        </Switch>

        <FormError message={error} />

        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" leadingIcon={isEdit ? RiCheckLine : RiAddLine} disabled={busy}>
            {busy
              ? t(isEdit ? "common.saving" : "webhooks.form.creating")
              : t(isEdit ? "common.save" : "webhooks.form.createSubmit")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
