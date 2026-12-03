"use client";

import { RiAlertLine, RiKey2Line } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import { api, errorMessage, type Schemas } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, ROLE_SCOPES, SCOPES, type Role, type Scope } from "@/lib/queries";

import { CopyButton } from "../publish/copy-button";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { AgentSubmitExplainer } from "./agent-submit";
import { SCOPE_LABEL } from "./labels";

const EXPIRY = ["30", "90", "365", "never", "custom"] as const;
type Expiry = (typeof EXPIRY)[number];

/** Today's date as `YYYY-MM-DD` in the reader's time zone, `days` from now. */
function localDay(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** The instant a token stops working: a preset from now, or the end of the chosen local day. */
function expiresAt(expiry: Expiry, day: string): string | null | undefined {
  if (expiry === "never") return null;
  if (expiry === "custom") {
    if (!day) return undefined;
    const [y, m, d] = day.split("-").map(Number);
    return new Date(y, m - 1, d, 23, 59, 59).toISOString();
  }
  return new Date(Date.now() + Number(expiry) * 86_400_000).toISOString();
}

/**
 * Create an API token (docs/09 §2): a name, scopes within your role, an expiry, and agent-submit.
 * The secret comes back once; the dialog then shows it with a copy button and does not close on an
 * outside click, so it is not lost by accident.
 */
export function TokenForm({ role, onClose }: { role: Role; onClose: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const allowed = ROLE_SCOPES[role];
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<Set<Scope>>(() => new Set<Scope>(["read", "write"]));
  const [expiry, setExpiry] = useState<Expiry>("90");
  const [day, setDay] = useState(() => localDay(30));
  const [agentSubmit, setAgentSubmit] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Schemas["TokenCreatedOut"] | null>(null);

  const canPublish = scopes.has("publish");

  function toggle(scope: Scope, on: boolean) {
    setScopes((previous) => {
      const next = new Set(previous);
      if (on) next.add(scope);
      else next.delete(scope);
      return next;
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setError(t("tokens.form.nameRequired"));
      return;
    }
    if (scopes.size === 0) {
      setError(t("tokens.form.scopesRequired"));
      return;
    }
    const expires = expiresAt(expiry, day);
    if (expires === undefined || (expires !== null && new Date(expires).getTime() <= Date.now())) {
      setError(t("errors.INVALID_EXPIRY"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await api<Schemas["TokenCreatedOut"]>("/api-tokens", {
        body: {
          name: name.trim(),
          // In the order the API lists them, so the request reads the same as the result.
          scopes: SCOPES.filter((scope) => scopes.has(scope)),
          expires_at: expires,
          allow_agent_submit: canPublish && agentSubmit,
        },
      });
      setCreated(result);
      await client.invalidateQueries({ queryKey: keys.tokensAll });
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  if (created) {
    return (
      <Modal isOpen onClose={onClose} title={t("tokens.secret.title")} dismissable={false} wide>
        <div className="flex flex-col gap-4">
          <p className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2.5 text-body-2-medium text-status-orange-text">
            <RiAlertLine className="mt-px size-4 shrink-0" aria-hidden />
            {t("tokens.secret.once")}
          </p>
          <div className="flex flex-col gap-1.5">
            <span className="text-body-medium text-text-primary">{created.token.name}</span>
            <code
              className="block rounded-xl bg-background-tertiary-default px-3 py-2.5 font-mono text-body-2-regular break-all text-text-primary select-all"
              dir="ltr"
            >
              {created.secret}
            </code>
            <div className="flex flex-wrap items-center gap-2">
              <CopyButton text={created.secret} label={t("tokens.secret.copy")} />
            </div>
          </div>
          <p className="text-body-2-regular text-text-secondary">{t("tokens.secret.usage")}</p>
          <div className="flex justify-end">
            <Button onClick={onClose}>{t("tokens.secret.done")}</Button>
          </div>
        </div>
      </Modal>
    );
  }

  return (
    <Modal isOpen onClose={onClose} title={t("tokens.form.title")} description={t("tokens.form.description")} wide>
      <form onSubmit={submit} className="flex flex-col gap-5" noValidate>
        <Input
          label={t("tokens.form.name")}
          hint={t("tokens.form.nameHint")}
          placeholder={t("tokens.form.namePlaceholder")}
          value={name}
          onChange={setName}
          maxLength={120}
          isRequired
          autoFocus
        />
        <fieldset className="flex flex-col gap-2.5">
          <legend className="mb-1.5 text-body-medium text-text-primary">{t("tokens.form.scopes")}</legend>
          {SCOPES.map((scope) => {
            const ok = allowed.includes(scope);
            return (
              <Checkbox
                key={scope}
                isSelected={ok && scopes.has(scope)}
                isDisabled={!ok}
                onChange={(on) => toggle(scope, on)}
                className="items-start"
              >
                <span className="flex flex-col gap-0.5">
                  {t(SCOPE_LABEL[scope].name)}
                  <span className="text-caption-1-regular text-text-tertiary">
                    {ok ? t(SCOPE_LABEL[scope].description) : t("tokens.scope.adminOnly")}
                  </span>
                </span>
              </Checkbox>
            );
          })}
          <span className="text-caption-1-regular text-text-tertiary">{t("tokens.form.scopesHint")}</span>
        </fieldset>
        <div className="flex flex-col gap-1.5">
          <span className="text-body-medium text-text-primary">{t("tokens.form.expiry")}</span>
          <SegmentedControl
            aria-label={t("tokens.form.expiry")}
            selectedKeys={[expiry]}
            onSelectionChange={(selection) => {
              const [key] = [...selection];
              if (key) setExpiry(key as Expiry);
            }}
            className="self-start"
          >
            {EXPIRY.map((id) => (
              <SegmentedControlItem key={id} id={id}>
                {t(`tokens.form.expiryOption.${id}`)}
              </SegmentedControlItem>
            ))}
          </SegmentedControl>
          {expiry === "custom" && (
            <Input
              aria-label={t("tokens.form.expiryDay")}
              type="date"
              value={day}
              onChange={setDay}
              className="max-w-[200px]"
            />
          )}
          <span className="text-caption-1-regular text-text-tertiary">
            {expiry === "never" ? t("tokens.form.neverHint") : t("tokens.form.expiryHint")}
          </span>
        </div>
        <div className="flex flex-col gap-2 rounded-2xl bg-background-secondary-default p-4 dark:bg-background-tertiary-default">
          <Switch isSelected={canPublish && agentSubmit} isDisabled={!canPublish} onChange={setAgentSubmit}>
            {t("tokens.agentSubmit.label")}
          </Switch>
          <AgentSubmitExplainer />
          {!canPublish && <p className="text-caption-1-medium text-text-tertiary">{t("tokens.agentSubmit.needsPublish")}</p>}
        </div>
        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" leadingIcon={RiKey2Line} disabled={busy}>
            {busy ? t("tokens.form.creating") : t("tokens.form.create")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
