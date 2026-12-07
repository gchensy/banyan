"use client";

import {
  RiAlertLine,
  RiArrowRightUpLine,
  RiBookOpenLine,
  RiGlobalLine,
  RiRobot2Line,
  RiShieldCheckLine,
  RiTerminalBoxLine,
  RiTimeLine,
} from "@remixicon/react";
import { useMemo } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, buttonStyles } from "@/components/base/buttons/button";
import { Tab, TabList, TabPanel, Tabs } from "@/components/base/tabs/tabs";
import { useI18n } from "@/lib/i18n/provider";
import { platformName, usePlatforms, type Platform } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { AppLink } from "../link";
import { Panel } from "../page";
import { CopyButton } from "../publish/copy-button";
import { Modal } from "../ui/modal";

const DEFAULT_ORIGIN = "http://127.0.0.1:8010";
const SKILL_PATH = "skills/banyan-ops/SKILL.md";
const AUTH_HEADER_TEMPLATE = "Authorization: Bearer <your-token>";
const STDIO_LOCAL_CMD = "BANYAN_TOKEN=<your-token> banyan mcp";
const STDIO_DOCKER_CMD = "docker exec -i -e BANYAN_TOKEN banyan banyan mcp";
const SSH_TUNNEL_CMD = "ssh -N -L 8010:127.0.0.1:8010 <user>@<your-server>";

const SCOPE_CODES = {
  read: "read",
  write: "write",
  publish: "publish",
} as const;

const RATE_LIMIT_VALUES = {
  totalPerMin: 60,
  writePerMin: 20,
  confirmPerDay: 50,
} as const;

/** Resolve the current Banyan HTTP origin in the browser, falling back to loopback 8010. */
export function resolveMcpOrigin(): string {
  if (typeof window === "undefined") return DEFAULT_ORIGIN;
  const { origin } = window.location;
  if (!origin || origin === "null" || !/^https?:\/\//i.test(origin)) return DEFAULT_ORIGIN;
  return origin.replace(/\/+$/, "");
}

interface McpSnippets {
  httpUrl: string;
  stdioLocalCmd: string;
  stdioDockerCmd: string;
  stdioClaudeJson: string;
  stdioCodexToml: string;
  stdioHermesYaml: string;
  stdioDockerJson: string;
  httpAuthHeader: string;
  httpClaudeJson: string;
  httpCodexToml: string;
  httpHermesYaml: string;
  sshTunnelCmd: string;
}

/**
 * Build ready-to-copy MCP client snippets. Uses `<your-token>` / `${BANYAN_TOKEN}` placeholders
 * exclusively — never interpolates real secrets — and passes `BANYAN_TOKEN` via environment
 * variables (never CLI argv) for stdio transports (docs/08 §3.1, skills/banyan-ops/README.md).
 */
export function buildMcpSnippets(origin: string): McpSnippets {
  const httpUrl = `${origin}/mcp`;
  return {
    httpUrl,
    stdioLocalCmd: STDIO_LOCAL_CMD,
    stdioDockerCmd: STDIO_DOCKER_CMD,
    stdioClaudeJson: JSON.stringify(
      {
        mcpServers: {
          banyan: {
            command: "banyan",
            args: ["mcp"],
            env: {
              BANYAN_TOKEN: "<your-token>",
            },
          },
        },
      },
      null,
      2,
    ),
    stdioCodexToml: [
      "[mcp_servers.banyan]",
      'command = "banyan"',
      'args = ["mcp"]',
      'env_vars = ["BANYAN_TOKEN"]',
    ].join("\n"),
    stdioHermesYaml: [
      "mcp_servers:",
      "  banyan:",
      "    command: banyan",
      '    args: ["mcp"]',
      "    env:",
      '      BANYAN_TOKEN: "${BANYAN_TOKEN}"',
    ].join("\n"),
    stdioDockerJson: JSON.stringify(
      {
        mcpServers: {
          banyan: {
            command: "docker",
            args: ["exec", "-i", "-e", "BANYAN_TOKEN", "banyan", "banyan", "mcp"],
            env: {
              BANYAN_TOKEN: "<your-token>",
            },
          },
        },
      },
      null,
      2,
    ),
    httpAuthHeader: AUTH_HEADER_TEMPLATE,
    httpClaudeJson: JSON.stringify(
      {
        mcpServers: {
          banyan: {
            type: "http",
            url: httpUrl,
            headers: {
              Authorization: "Bearer <your-token>",
            },
          },
        },
      },
      null,
      2,
    ),
    httpCodexToml: [
      "[mcp_servers.banyan]",
      `url = "${httpUrl}"`,
      'bearer_token_env_var = "BANYAN_TOKEN"',
    ].join("\n"),
    httpHermesYaml: [
      "mcp_servers:",
      "  banyan:",
      `    url: "${httpUrl}"`,
      "    headers:",
      '      Authorization: "Bearer ${BANYAN_TOKEN}"',
    ].join("\n"),
    sshTunnelCmd: SSH_TUNNEL_CMD,
  };
}

/**
 * Compact "Connect an AI Agent (MCP)" side panel shown alongside API token management on
 * `/settings/tokens`, linking both to the full tabbed setup modal and to `/settings/agent-runs`.
 */
export function McpSetupPanel({ onOpenGuide }: { onOpenGuide: () => void }) {
  const { t } = useI18n();
  const origin = useMemo(resolveMcpOrigin, []);
  const snippets = useMemo(() => buildMcpSnippets(origin), [origin]);

  return (
    <Panel title={t("tokens.mcpGuide.title")}>
      <div className="flex flex-col gap-3 text-body-2-regular text-text-secondary">
        <p>{t("tokens.mcpGuide.intro")}</p>

        <div className="flex flex-col gap-1.5">
          <span className="text-caption-1-medium text-text-tertiary">{t("tokens.mcpGuide.quickStdioLabel")}</span>
          <code
            className="block overflow-x-auto rounded-xl bg-background-primary-default px-3 py-2 font-mono text-caption-1-regular break-all text-text-primary select-all dark:bg-background-tertiary-default"
            dir="ltr"
          >
            {snippets.stdioLocalCmd}
          </code>
        </div>

        <div className="flex flex-col gap-1.5">
          <span className="text-caption-1-medium text-text-tertiary">{t("tokens.mcpGuide.quickHttpLabel")}</span>
          <code
            className="block overflow-x-auto rounded-xl bg-background-primary-default px-3 py-2 font-mono text-caption-1-regular break-all text-text-primary select-all dark:bg-background-tertiary-default"
            dir="ltr"
          >
            {snippets.httpUrl}
          </code>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <Chip variant="caption" color="soft">
            {t("tokens.mcpGuide.limits.totalShort", { limit: RATE_LIMIT_VALUES.totalPerMin })}
          </Chip>
          <Chip variant="caption" color="soft">
            {t("tokens.mcpGuide.limits.writeShort", { limit: RATE_LIMIT_VALUES.writePerMin })}
          </Chip>
          <Chip variant="caption" color="soft">
            {t("tokens.mcpGuide.limits.confirmShort", { limit: RATE_LIMIT_VALUES.confirmPerDay })}
          </Chip>
        </div>

        <p className="text-caption-1-regular text-text-tertiary">
          {t("tokens.mcpGuide.skillInline", { path: SKILL_PATH })}
        </p>

        <div className="flex flex-wrap gap-2 pt-1">
          <Button variant="secondary" size="small" leadingIcon={RiTerminalBoxLine} onClick={onOpenGuide}>
            {t("tokens.mcpGuide.openFull")}
          </Button>
          <AppLink
            href="/settings/agent-runs"
            className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.ghost)}
          >
            <RiRobot2Line className={buttonStyles.icon.small} aria-hidden />
            <span className={buttonStyles.label.small}>{t("tokens.mcpGuide.viewRuns")}</span>
            <RiArrowRightUpLine className={buttonStyles.icon.small} aria-hidden />
          </AppLink>
        </div>
      </div>
    </Panel>
  );
}

/**
 * Full "Connect an AI Agent (MCP)" setup modal with copyable stdio (Claude Code / Codex / Hermes /
 * Docker) & Streamable HTTP snippets, explicit transport security warnings, scope/risk matrix,
 * per-token rate limits, and `skills/banyan-ops/SKILL.md` pointer.
 */
export function McpSetupModal({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const origin = useMemo(resolveMcpOrigin, []);
  const snippets = useMemo(() => buildMcpSnippets(origin), [origin]);

  const byRisk = (level: Platform["risk_level"]) =>
    (platforms.data ?? [])
      .filter((p) => p.risk_level === level)
      .map((p) => platformName(p, p.code, locale))
      .join(t("common.listSeparator"));

  const lowPlatforms = byRisk("low");
  const mediumPlatforms = byRisk("medium");
  const highPlatforms = byRisk("high");

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      size="xl"
      title={t("tokens.mcpGuide.title")}
      description={t("tokens.mcpGuide.modalDescription")}
    >
      <div className="flex flex-col gap-5">
        <Tabs defaultSelectedKey="stdio">
          <TabList aria-label={t("tokens.mcpGuide.tabsAria")}>
            <Tab id="stdio" icon={RiTerminalBoxLine}>
              {t("tokens.mcpGuide.tabs.stdio")}
            </Tab>
            <Tab id="http" icon={RiGlobalLine}>
              {t("tokens.mcpGuide.tabs.http")}
            </Tab>
            <Tab id="reference" icon={RiShieldCheckLine}>
              {t("tokens.mcpGuide.tabs.reference")}
            </Tab>
          </TabList>

          <TabPanel id="stdio" className="flex flex-col gap-4 pt-1">
            <div className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2.5 text-body-2-medium text-status-orange-text">
              <RiAlertLine className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>{t("tokens.mcpGuide.stdio.envRule")}</span>
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <SnippetCard
                title={t("tokens.mcpGuide.stdio.localShellTitle")}
                hint={t("tokens.mcpGuide.stdio.localShellHint")}
                code={snippets.stdioLocalCmd}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.stdio.dockerShellTitle")}
                hint={t("tokens.mcpGuide.stdio.dockerShellHint")}
                code={snippets.stdioDockerCmd}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <SnippetCard
                title={t("tokens.mcpGuide.stdio.claudeTitle")}
                hint={t("tokens.mcpGuide.stdio.claudeHint")}
                code={snippets.stdioClaudeJson}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.stdio.dockerJsonTitle")}
                hint={t("tokens.mcpGuide.stdio.dockerJsonHint")}
                code={snippets.stdioDockerJson}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.stdio.codexTitle")}
                hint={t("tokens.mcpGuide.stdio.codexHint")}
                code={snippets.stdioCodexToml}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.stdio.hermesTitle")}
                hint={t("tokens.mcpGuide.stdio.hermesHint")}
                code={snippets.stdioHermesYaml}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
            </div>
          </TabPanel>

          <TabPanel id="http" className="flex flex-col gap-4 pt-1">
            <div className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2.5 text-body-2-medium text-status-orange-text">
              <RiAlertLine className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>{t("tokens.mcpGuide.http.publicWarning")}</span>
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <SnippetCard
                title={t("tokens.mcpGuide.http.endpointTitle")}
                hint={t("tokens.mcpGuide.http.endpointHint")}
                code={snippets.httpUrl}
                copyLabel={t("tokens.mcpGuide.copyUrl")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.http.headerTitle")}
                hint={t("tokens.mcpGuide.http.headerHint")}
                code={snippets.httpAuthHeader}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              <SnippetCard
                title={t("tokens.mcpGuide.http.claudeTitle")}
                hint={t("tokens.mcpGuide.http.claudeHint")}
                code={snippets.httpClaudeJson}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.http.codexTitle")}
                hint={t("tokens.mcpGuide.http.codexHint")}
                code={snippets.httpCodexToml}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.http.hermesTitle")}
                hint={t("tokens.mcpGuide.http.hermesHint")}
                code={snippets.httpHermesYaml}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
              <SnippetCard
                title={t("tokens.mcpGuide.http.sshTunnelTitle")}
                hint={t("tokens.mcpGuide.http.sshTunnelHint")}
                code={snippets.sshTunnelCmd}
                copyLabel={t("tokens.mcpGuide.copySnippet")}
              />
            </div>
          </TabPanel>

          <TabPanel id="reference" className="flex flex-col gap-4 pt-1">
            <div className="grid gap-3 md:grid-cols-2">
              <section className="flex flex-col gap-2.5 rounded-2xl border border-separator-border bg-background-secondary-default p-4 dark:bg-background-tertiary-default">
                <h3 className="text-body-semibold text-text-primary">{t("tokens.mcpGuide.scopes.title")}</h3>
                <dl className="flex flex-col gap-2 text-body-2-regular">
                  <div className="flex flex-col gap-0.5">
                    <dt className="flex items-center gap-1.5">
                      <Chip variant="caption" color="soft" className="font-mono" dir="ltr">
                        {SCOPE_CODES.read}
                      </Chip>
                      <span className="text-body-2-medium text-text-primary">{t("tokens.scope.read")}</span>
                    </dt>
                    <dd className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.scopes.read")}</dd>
                  </div>
                  <div className="flex flex-col gap-0.5">
                    <dt className="flex items-center gap-1.5">
                      <Chip variant="caption" color="soft" className="font-mono" dir="ltr">
                        {SCOPE_CODES.write}
                      </Chip>
                      <span className="text-body-2-medium text-text-primary">{t("tokens.scope.write")}</span>
                    </dt>
                    <dd className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.scopes.write")}</dd>
                  </div>
                  <div className="flex flex-col gap-0.5">
                    <dt className="flex items-center gap-1.5">
                      <Chip variant="caption" color="blue" className="font-mono" dir="ltr">
                        {SCOPE_CODES.publish}
                      </Chip>
                      <span className="text-body-2-medium text-text-primary">{t("tokens.scope.publish")}</span>
                    </dt>
                    <dd className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.scopes.publish")}</dd>
                  </div>
                </dl>
              </section>

              <section className="flex flex-col gap-2.5 rounded-2xl border border-separator-border bg-background-secondary-default p-4 dark:bg-background-tertiary-default">
                <div className="flex items-center gap-1.5">
                  <RiTimeLine className="size-4 shrink-0 text-foreground-icon-secondary" aria-hidden />
                  <h3 className="text-body-semibold text-text-primary">{t("tokens.mcpGuide.limits.title")}</h3>
                </div>
                <dl className="flex flex-col gap-2 text-body-2-regular">
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.limits.totalLabel")}</dt>
                    <dd className="font-mono text-caption-1-semibold text-text-primary">
                      {t("tokens.mcpGuide.limits.perMin", { limit: RATE_LIMIT_VALUES.totalPerMin })}
                    </dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.limits.writeLabel")}</dt>
                    <dd className="font-mono text-caption-1-semibold text-text-primary">
                      {t("tokens.mcpGuide.limits.perMin", { limit: RATE_LIMIT_VALUES.writePerMin })}
                    </dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.limits.confirmLabel")}</dt>
                    <dd className="font-mono text-caption-1-semibold text-text-primary">
                      {t("tokens.mcpGuide.limits.perDay", { limit: RATE_LIMIT_VALUES.confirmPerDay })}
                    </dd>
                  </div>
                </dl>
                <p className="border-t border-separator-border pt-2 text-caption-1-regular text-text-tertiary">
                  {t("tokens.mcpGuide.limits.exceededNote")}
                </p>
              </section>
            </div>

            <section className="flex flex-col gap-2.5 rounded-2xl border border-separator-border bg-background-secondary-default p-4 dark:bg-background-tertiary-default">
              <div className="flex flex-col gap-0.5">
                <h3 className="text-body-semibold text-text-primary">{t("tokens.mcpGuide.riskMatrix.title")}</h3>
                <p className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.riskMatrix.subtitle")}</p>
              </div>
              <div className="grid gap-2.5 md:grid-cols-3">
                <div className="flex flex-col gap-1.5 rounded-xl bg-background-primary-default p-3 dark:bg-background-secondary-default">
                  <div className="flex items-center justify-between gap-2">
                    <Chip variant="caption" color="lime">
                      {t("tokens.mcpGuide.riskMatrix.low")}
                    </Chip>
                    {lowPlatforms && (
                      <span className="truncate text-caption-1-medium text-text-secondary">{lowPlatforms}</span>
                    )}
                  </div>
                  <p className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.riskMatrix.lowRule")}</p>
                </div>

                <div className="flex flex-col gap-1.5 rounded-xl bg-background-primary-default p-3 dark:bg-background-secondary-default">
                  <div className="flex items-center justify-between gap-2">
                    <Chip variant="caption" color="orange">
                      {t("tokens.mcpGuide.riskMatrix.medium")}
                    </Chip>
                    {mediumPlatforms && (
                      <span className="truncate text-caption-1-medium text-text-secondary">{mediumPlatforms}</span>
                    )}
                  </div>
                  <p className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.riskMatrix.mediumRule")}</p>
                </div>

                <div className="flex flex-col gap-1.5 rounded-xl bg-background-primary-default p-3 dark:bg-background-secondary-default">
                  <div className="flex items-center justify-between gap-2">
                    <Chip variant="caption" color="rose">
                      {t("tokens.mcpGuide.riskMatrix.high")}
                    </Chip>
                    {highPlatforms && (
                      <span className="truncate text-caption-1-medium text-text-secondary">{highPlatforms}</span>
                    )}
                  </div>
                  <p className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.riskMatrix.highRule")}</p>
                </div>
              </div>
            </section>

            <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-separator-border bg-background-secondary-default p-4 dark:bg-background-tertiary-default">
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <div className="flex items-center gap-1.5">
                  <RiBookOpenLine className="size-4 shrink-0 text-foreground-icon-secondary" aria-hidden />
                  <h3 className="text-body-semibold text-text-primary">{t("tokens.mcpGuide.skill.title")}</h3>
                </div>
                <p className="text-caption-1-regular text-text-secondary">{t("tokens.mcpGuide.skill.body")}</p>
                <code className="font-mono text-caption-1-medium text-text-primary select-all" dir="ltr">
                  {SKILL_PATH}
                </code>
              </div>
              <CopyButton text={SKILL_PATH} label={t("tokens.mcpGuide.skill.copyPath")} />
            </section>
          </TabPanel>
        </Tabs>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-separator-border pt-3">
          <AppLink
            href="/settings/agent-runs"
            onClick={onClose}
            className={cx(buttonStyles.base, buttonStyles.size.small, buttonStyles.variant.secondary)}
          >
            <RiRobot2Line className={buttonStyles.icon.small} aria-hidden />
            <span className={buttonStyles.label.small}>{t("tokens.mcpGuide.viewRuns")}</span>
            <RiArrowRightUpLine className={buttonStyles.icon.small} aria-hidden />
          </AppLink>
          <Button size="small" onClick={onClose}>
            {t("common.close")}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

function SnippetCard({
  title,
  hint,
  code,
  copyLabel,
}: {
  title: string;
  hint: string;
  code: string;
  copyLabel: string;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-2xl border border-separator-border bg-background-secondary-default p-3.5 dark:bg-background-tertiary-default">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h3 className="text-body-2-semibold text-text-primary">{title}</h3>
          <p className="text-caption-1-regular text-text-tertiary">{hint}</p>
        </div>
        <CopyButton text={code} label={copyLabel} />
      </div>
      <pre
        className="overflow-x-auto rounded-xl bg-background-primary-default p-3 font-mono text-caption-1-regular text-text-primary select-all dark:bg-background-secondary-default"
        dir="ltr"
      >
        {code}
      </pre>
    </div>
  );
}
