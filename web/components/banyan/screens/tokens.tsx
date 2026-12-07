"use client";

import {
  RiAddLine,
  RiArrowDownSLine,
  RiArrowUpSLine,
  RiForbidLine,
  RiKey2Line,
  RiRobot2Line,
  RiTerminalBoxLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, buttonStyles } from "@/components/base/buttons/button";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, SCOPES, useEveryone, useTokens, type ApiToken } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { useCurrentUser } from "../auth";
import { AppLink } from "../link";
import { PageHeader, Panel } from "../page";
import { AgentSubmitExplainer } from "../settings/agent-submit";
import { SCOPE_LABEL, TOKEN_STATE, tokenState } from "../settings/labels";
import { McpSetupModal, McpSetupPanel } from "../settings/mcp-setup-guide";
import { TokenForm } from "../settings/token-form";
import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

type View = "mine" | "everyone";

/**
 * `/settings/tokens`: your API tokens for agents and scripts (docs/09 §2, docs/11 §3). Managing
 * tokens is for a person only; an administrator may also see and revoke everyone's.
 */
export function TokensScreen() {
  const { t } = useI18n();
  const { user } = useCurrentUser();
  const client = useQueryClient();
  const notify = useNotice();
  const isAdmin = user.role === "admin";
  const [view, setView] = useState<View>("mine");
  const everyone = isAdmin && view === "everyone";
  const tokens = useTokens(everyone);
  const people = useEveryone(everyone);
  const [creating, setCreating] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [revoking, setRevoking] = useState<ApiToken | null>(null);
  const [enabling, setEnabling] = useState<ApiToken | null>(null);
  const [showInactive, setShowInactive] = useState(false);

  const usernames = useMemo(() => new Map((people.data ?? []).map((p) => [p.id, p.username])), [people.data]);
  const [active, inactive] = useMemo(() => {
    const list = tokens.data ?? [];
    return [list.filter((tk) => tokenState(tk) === "active"), list.filter((tk) => tokenState(tk) !== "active")];
  }, [tokens.data]);

  const owner = (token: ApiToken) => (everyone && token.user_id !== user.id ? usernames.get(token.user_id) ?? null : null);
  const row = (token: ApiToken) => (
    <TokenRow
      key={token.id}
      token={token}
      owner={owner(token)}
      mine={token.user_id === user.id}
      onRevoke={() => setRevoking(token)}
      onEnable={() => setEnabling(token)}
    />
  );

  return (
    <>
      <PageHeader
        title={t("tokens.title")}
        subtitle={t("tokens.subtitle")}
        actions={
          <>
            {isAdmin && (
              <SegmentedControl
                aria-label={t("tokens.view")}
                selectedKeys={[view]}
                onSelectionChange={(selection) => {
                  const [key] = [...selection];
                  if (key) setView(key as View);
                }}
              >
                <SegmentedControlItem id="mine">{t("tokens.mine")}</SegmentedControlItem>
                <SegmentedControlItem id="everyone">{t("tokens.everyone")}</SegmentedControlItem>
              </SegmentedControl>
            )}
            <Button variant="secondary" size="small" leadingIcon={RiTerminalBoxLine} onClick={() => setGuideOpen(true)}>
              {t("tokens.mcpGuide.openButton")}
            </Button>
            <AppLink
              href="/settings/agent-runs"
              className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.secondary)}
            >
              <RiRobot2Line className={buttonStyles.icon.small} aria-hidden />
              <span className={buttonStyles.label.small}>{t("tokens.mcpGuide.viewRuns")}</span>
            </AppLink>
            <Button size="small" leadingIcon={RiAddLine} onClick={() => setCreating(true)}>
              {t("tokens.create")}
            </Button>
          </>
        }
      />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="flex min-w-0 flex-col gap-4">
          {tokens.isPending ? (
            <Skeleton className="h-[200px]" />
          ) : tokens.isError ? (
            <ErrorState error={tokens.error} onRetry={() => void tokens.refetch()} />
          ) : tokens.data.length === 0 ? (
            <EmptyState
              icon={RiKey2Line}
              title={t("tokens.emptyTitle")}
              body={t("tokens.emptyBody")}
              action={
                <Button size="small" leadingIcon={RiAddLine} onClick={() => setCreating(true)}>
                  {t("tokens.create")}
                </Button>
              }
            />
          ) : (
            <>
              {active.length > 0 ? (
                <ul className={cx("flex flex-col gap-2", tokens.isPlaceholderData && "opacity-60 transition-opacity")}>
                  {active.map(row)}
                </ul>
              ) : (
                <p className="rounded-2xl bg-background-secondary-default px-4 py-6 text-center text-body-regular text-text-secondary">
                  {t("tokens.noneActive")}
                </p>
              )}
              {inactive.length > 0 && (
                <div className="flex flex-col gap-2">
                  <Button
                    variant="ghost"
                    size="small"
                    className="self-start"
                    trailingIcon={showInactive ? RiArrowUpSLine : RiArrowDownSLine}
                    aria-expanded={showInactive}
                    onClick={() => setShowInactive((open) => !open)}
                  >
                    {t("tokens.inactive", { count: inactive.length })}
                  </Button>
                  {showInactive && <ul className="flex flex-col gap-2">{inactive.map(row)}</ul>}
                </div>
              )}
            </>
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <McpSetupPanel onOpenGuide={() => setGuideOpen(true)} />
          <Panel title={t("tokens.about.title")}>
            <div className="flex flex-col gap-3 text-body-2-regular text-text-secondary">
              <p>{t("tokens.about.scopes")}</p>
              <p>{t("tokens.about.humanOnly")}</p>
              <h3 className="pt-1 text-body-semibold text-text-primary">{t("tokens.agentSubmit.label")}</h3>
              <AgentSubmitExplainer />
            </div>
          </Panel>
        </div>
      </div>

      {creating && <TokenForm role={user.role} onClose={() => setCreating(false)} />}
      {guideOpen && <McpSetupModal isOpen onClose={() => setGuideOpen(false)} />}
      <ConfirmDelete
        isOpen={revoking !== null}
        onClose={() => setRevoking(null)}
        title={t("tokens.revokeTitle", { name: revoking?.name ?? "" })}
        description={t("tokens.revokeBody")}
        confirmLabel={t("tokens.revoke")}
        icon={RiForbidLine}
        onConfirm={async () => {
          if (!revoking) return;
          await api(`/api-tokens/${revoking.id}`, { method: "DELETE" });
          await client.invalidateQueries({ queryKey: keys.tokensAll });
          notify(t("tokens.revoked"));
        }}
      />
      {enabling && <EnableAgentSubmit token={enabling} onClose={() => setEnabling(null)} />}
    </>
  );
}

function TokenRow({
  token,
  owner,
  mine,
  onRevoke,
  onEnable,
}: {
  token: ApiToken;
  /** Someone else's username, in the administrator's view of everyone's tokens. */
  owner: string | null;
  mine: boolean;
  onRevoke: () => void;
  onEnable: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const state = tokenState(token);
  const hasPublish = token.scopes.includes("publish");

  async function turnOff() {
    setBusy(true);
    setError(null);
    try {
      await api(`/api-tokens/${token.id}`, { method: "PATCH", body: { allow_agent_submit: false } });
      await client.invalidateQueries({ queryKey: keys.tokensAll });
      notify(t("tokens.agentSubmit.turnedOff"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  const facts = [
    t("tokens.createdAt", { time: formatDateTime(token.created_at, locale) }),
    token.last_used_at ? t("tokens.lastUsed", { time: formatRelative(token.last_used_at, locale) }) : t("tokens.neverUsed"),
    token.revoked_at
      ? t("tokens.revokedAt", { time: formatDateTime(token.revoked_at, locale) })
      : token.expires_at
        ? t(state === "expired" ? "tokens.expiredAt" : "tokens.expiresAt", { time: formatDateTime(token.expires_at, locale) })
        : t("tokens.noExpiry"),
  ];

  const switchHint = !mine
    ? t("tokens.agentSubmit.ownerOnly")
    : !hasPublish
      ? t("tokens.agentSubmit.noPublish")
      : token.allow_agent_submit
        ? t("tokens.agentSubmit.onHint")
        : t("tokens.agentSubmit.offHint");

  return (
    <li
      className={cx(
        "flex flex-col gap-3 rounded-xl bg-background-primary-default px-4 py-3 shadow-xs dark:bg-background-secondary-default",
        state !== "active" && "opacity-70",
      )}
    >
      <div className="flex flex-wrap items-start gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-background-secondary-default dark:bg-background-tertiary-default">
          <RiKey2Line className="size-5 text-foreground-icon-secondary" aria-hidden />
        </span>
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="truncate text-body-semibold text-text-primary">{token.name}</span>
            {owner && <span className="text-body-2-regular text-text-tertiary">@{owner}</span>}
            <Chip variant="caption" color={TOKEN_STATE[state].color}>
              {t(TOKEN_STATE[state].label)}
            </Chip>
          </div>
          <div role="group" className="flex flex-wrap gap-1" aria-label={t("tokens.form.scopes")}>
            {SCOPES.filter((scope) => token.scopes.includes(scope)).map((scope) => (
              <Chip key={scope} variant="caption" color={scope === "admin" ? "orange" : scope === "publish" ? "blue" : "soft"}>
                {t(SCOPE_LABEL[scope].name)}
              </Chip>
            ))}
          </div>
          <p className="text-caption-1-regular text-text-tertiary">{facts.join(" · ")}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <AppLink
            href={`/settings/agent-runs?token_id=${encodeURIComponent(token.id)}`}
            className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.ghost)}
          >
            <RiRobot2Line className={buttonStyles.icon.small} aria-hidden />
            <span className={buttonStyles.label.small}>{t("tokens.viewRuns")}</span>
          </AppLink>
          {state !== "revoked" && (
            <Button variant="secondary" size="small" leadingIcon={RiForbidLine} onClick={onRevoke}>
              {t("tokens.revoke")}
            </Button>
          )}
        </div>
      </div>
      {state === "active" && (
        <div className="flex flex-col gap-1 border-t border-separator-border pt-3">
          <Switch
            size="sm"
            isSelected={token.allow_agent_submit}
            isDisabled={busy || !mine || (!hasPublish && !token.allow_agent_submit)}
            onChange={(on) => (on ? onEnable() : void turnOff())}
          >
            {t("tokens.agentSubmit.label")}
          </Switch>
          <p className="text-caption-1-regular text-text-tertiary">{switchHint}</p>
        </div>
      )}
      <FormError message={error} />
    </li>
  );
}

/** Turning agent-submit on is a decision worth a second look, so it says again what it allows. */
function EnableAgentSubmit({ token, onClose }: { token: ApiToken; onClose: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <Modal isOpen onClose={onClose} title={t("tokens.agentSubmit.confirmTitle", { name: token.name })}>
      <AgentSubmitExplainer />
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          {t("common.cancel")}
        </Button>
        <Button
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              await api(`/api-tokens/${token.id}`, { method: "PATCH", body: { allow_agent_submit: true } });
              await client.invalidateQueries({ queryKey: keys.tokensAll });
              notify(t("tokens.agentSubmit.turnedOn"));
              onClose();
            } catch (err) {
              setError(errorMessage(err, t));
              setBusy(false);
            }
          }}
        >
          {t("tokens.agentSubmit.confirm")}
        </Button>
      </div>
    </Modal>
  );
}
