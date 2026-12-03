"use client";

import {
  RiAlertFill,
  RiArrowGoBackLine,
  RiCheckboxCircleFill,
  RiCheckDoubleLine,
  RiCloseCircleFill,
  RiIndeterminateCircleLine,
  RiInformationFill,
  RiLoader4Line,
  RiRobot2Line,
} from "@remixicon/react";
import type { ComponentType } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { materialFileUrl } from "@/lib/api";
import { formatDateTime, parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import type { Issue, Validation, Variant } from "@/lib/queries";
import { cleanTags, type ContentRules } from "@/lib/rules";
import { cx } from "@/utils/cx";

import { Panel } from "../page";
import { FormError } from "../ui/form-error";
import type { Draft } from "./draft";
import { issueText, mediaNamer } from "./issues";
import { VariantStatusChip } from "./labels";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;
type Translate = ReturnType<typeof useI18n>["t"];
type Level = Issue["level"];
type CheckState = Level | "pass" | "unknown";

const LEVEL_ORDER: Level[] = ["block", "warn", "info"];

const STATE_ICON: Record<CheckState, { icon: IconComponent; className: string; label: Parameters<Translate>[0] }> = {
  block: { icon: RiCloseCircleFill, className: "text-text-error-primary", label: "editor.checks.state.block" },
  warn: { icon: RiAlertFill, className: "text-status-yellow-text", label: "editor.checks.state.warn" },
  info: { icon: RiInformationFill, className: "text-foreground-icon-tertiary", label: "editor.checks.state.info" },
  pass: { icon: RiCheckboxCircleFill, className: "text-status-lime-text", label: "editor.checks.state.pass" },
  unknown: { icon: RiIndeterminateCircleLine, className: "text-foreground-icon-quaternary", label: "editor.checks.state.unknown" },
};

interface Check {
  key: string;
  label: string;
  rules: string[];
}

/** What the registry checks for this platform and post type, in words (docs/05 §3). */
function checklist(rules: ContentRules, t: Translate): Check[] {
  const checks: Check[] = [];
  if (rules.title_required || rules.title_max !== null) {
    checks.push({
      key: "title",
      label:
        rules.title_required && rules.title_max !== null
          ? t("editor.checks.titleRequiredMax", { max: rules.title_max })
          : rules.title_required
            ? t("editor.checks.titleRequired")
            : t("editor.checks.titleMax", { max: rules.title_max ?? 0 }),
      rules: ["title_required", "title_length"],
    });
  }
  const counter = t(rules.body_counter === "x_weighted" ? "editor.checks.counterX" : "editor.checks.counterPlain");
  checks.push({
    key: "body",
    label: [
      rules.body_max !== null ? t("editor.checks.bodyMax", { max: rules.body_max, counter }) : t("editor.checks.bodyAny"),
      rules.body_recommended
        ? t("editor.checks.bodyRecommended", { min: rules.body_recommended[0], max: rules.body_recommended[1] })
        : "",
    ]
      .filter(Boolean)
      .join(t("common.listSeparator")),
    rules: ["body_required", "body_length", "body_recommended"],
  });
  if (rules.thread) {
    checks.push({
      key: "thread",
      label: t("editor.checks.thread", { max: rules.body_max ?? 0 }),
      rules: ["thread_empty", "thread_length"],
    });
  }
  checks.push({
    key: "media",
    label: t("editor.checks.media"),
    rules: ["media_kind", "media_min", "media_max", "media_ratio", "media_missing"],
  });
  if (rules.cover !== null) {
    checks.push({
      key: "cover",
      label: t(rules.cover === "required" ? "editor.checks.coverRequired" : "editor.checks.coverOptional"),
      rules: ["cover_required", "cover_ratio"],
    });
  }
  checks.push({
    key: "tags",
    label:
      rules.tag_max !== null
        ? t("editor.checks.tagsMax", { max: rules.tag_max })
        : t("editor.checks.tags"),
    rules: ["tag_invalid", "tag_count"],
  });
  checks.push({ key: "words", label: t("editor.checks.words"), rules: ["sensitive_word", "commercial_word"] });
  return checks;
}

function stateOf(check: Check, validation: Validation | null): CheckState {
  if (!validation) return "unknown";
  const levels = validation.issues.filter((issue) => check.rules.includes(issue.rule)).map((issue) => issue.level);
  return LEVEL_ORDER.find((level) => levels.includes(level)) ?? "pass";
}

/** The right column: review status and approval, the checklist with issues, and the preview. */
export function ChecksPanel({
  variant,
  draft,
  dirty,
  rules,
  renderedBody,
  validation,
  checking,
  checkError,
  reviewError,
  reviewing,
  meId,
  typeName,
  onLocate,
  onApprove,
  onUnapprove,
  className,
}: {
  variant: Variant;
  draft: Draft;
  dirty: boolean;
  rules: ContentRules | undefined;
  /** The body as it will be posted: the server's rendering when it is for what is on screen. */
  renderedBody: string;
  validation: Validation | null;
  checking: boolean;
  checkError: string | null;
  reviewError: string | null;
  reviewing: boolean;
  meId: string | undefined;
  typeName: (type: string) => string;
  onLocate: (issue: Issue) => void;
  onApprove: () => void;
  onUnapprove: () => void;
  className?: string;
}) {
  const { t, locale } = useI18n();
  const checks = rules ? checklist(rules, t) : [];
  // Every issue is listed, including rules no checklist line covers (an unsupported post type, say).
  const issues = [...(validation?.issues ?? [])].sort(
    (a, b) => LEVEL_ORDER.indexOf(a.level) - LEVEL_ORDER.indexOf(b.level),
  );
  const body = renderedBody;
  const listTags = rules?.tag_syntax === "list" ? cleanTags(parseTags(draft.tags)) : [];
  const status = variant.status;

  return (
    <div className={cx("flex min-w-0 flex-col gap-4", className)}>
      <Panel title={t("editor.review.title")}>
        <div className="flex flex-wrap items-center gap-2">
          <VariantStatusChip status={status} />
          {dirty && (
            <Chip variant="caption" color="yellow">
              {t("editor.unsavedShort")}
            </Chip>
          )}
          <span className="text-caption-1-regular text-text-tertiary tabular-nums">
            {t("editor.version", { version: variant.version })}
          </span>
        </div>
        {variant.agent_modified_at && (
          <div className="flex items-start gap-2 rounded-xl bg-status-purple-background px-3 py-2 text-status-purple-text">
            <RiRobot2Line className="mt-0.5 size-4 shrink-0" aria-hidden />
            <p className="text-body-2-medium">
              {t("editor.review.agent", { time: formatDateTime(variant.agent_modified_at, locale) })}
            </p>
          </div>
        )}
        <p className="text-body-2-regular text-text-secondary">
          {status === "approved" && variant.approved_at
            ? variant.approved_by && variant.approved_by === meId
              ? t("editor.review.approvedByYou", { time: formatDateTime(variant.approved_at, locale) })
              : t("editor.review.approvedAt", { time: formatDateTime(variant.approved_at, locale) })
            : dirty
              ? t("editor.review.saveFirst")
              : status === "valid"
                ? t("editor.review.ready")
                : status === "draft"
                  ? t("editor.review.fixFirst")
                  : t("editor.review.emptyFirst")}
        </p>
        <FormError message={reviewError} />
        <div className="flex flex-wrap gap-2">
          {status === "approved" ? (
            <Button variant="secondary" leadingIcon={RiArrowGoBackLine} disabled={reviewing} onClick={onUnapprove}>
              {t("editor.review.unapprove")}
            </Button>
          ) : (
            <Button
              leadingIcon={RiCheckDoubleLine}
              disabled={reviewing || dirty || status !== "valid"}
              onClick={onApprove}
            >
              {t("editor.review.approve")}
            </Button>
          )}
        </div>
      </Panel>

      <Panel
        title={
          <span className="flex items-center justify-between gap-2">
            {t("editor.checks.title")}
            {checking && (
              <span className="inline-flex items-center gap-1 text-caption-1-medium text-text-tertiary">
                <RiLoader4Line className="size-3.5 animate-spin" aria-hidden />
                {t("editor.checks.checking")}
              </span>
            )}
          </span>
        }
      >
        <FormError message={checkError} />
        <ul className="flex flex-col gap-1.5" aria-label={t("editor.checks.list")}>
          {checks.map((check) => {
            const state = stateOf(check, validation);
            const meta = STATE_ICON[state];
            return (
              <li key={check.key} className="flex items-start gap-2 text-body-2-regular text-text-secondary">
                <meta.icon className={cx("mt-0.5 size-4 shrink-0", meta.className)} aria-hidden />
                <span className="sr-only">{t(meta.label)}</span>
                {check.label}
              </li>
            );
          })}
        </ul>
        {validation && issues.length === 0 && (
          <p className="text-body-2-medium text-status-lime-text">{t("editor.checks.allPass")}</p>
        )}
        {!validation && !checking && <p className="text-body-2-regular text-text-tertiary">{t("editor.checks.notYet")}</p>}
        {issues.length > 0 && (
          <ul className="flex flex-col gap-1.5" aria-label={t("editor.checks.issues")}>
            {issues.map((issue, i) => {
              const meta = STATE_ICON[issue.level];
              return (
                <li key={i}>
                  <button
                    type="button"
                    onClick={() => onLocate(issue)}
                    className={cx(
                      "flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-start text-body-2-medium outline-none",
                      "hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                      issue.level === "block"
                        ? "text-text-error-primary"
                        : issue.level === "warn"
                          ? "text-status-yellow-text"
                          : "text-text-secondary",
                    )}
                  >
                    <meta.icon className={cx("mt-0.5 size-4 shrink-0", meta.className)} aria-hidden />
                    <span className="sr-only">{t(meta.label)}</span>
                    <span className="min-w-0">{issueText(issue, t, rules, typeName, mediaNamer(draft.media, t))}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </Panel>

      <Panel title={t("editor.preview.title")}>
        {variant.status === "empty" && !dirty ? (
          <p className="text-body-2-regular text-text-tertiary">{t("editor.preview.empty")}</p>
        ) : (
          <div className="flex flex-col gap-3 rounded-xl bg-background-primary-default p-3 shadow-xs dark:bg-background-tertiary-default">
            {draft.media.some((m) => m.kind === "image") && (
              <div className="flex gap-1.5 overflow-x-auto">
                {draft.media
                  .filter((m) => m.kind === "image")
                  .map((m) => (
                    <span key={`${m.material_id}-${m.role}`} className="relative size-16 shrink-0 overflow-hidden rounded-lg bg-background-tertiary-default">
                      <img src={materialFileUrl(m.material_id, "thumb")} alt="" className="size-full object-cover" />
                      {m.role === "cover" && (
                        <span className="absolute inset-x-0 bottom-0 bg-black/50 py-px text-center text-caption-2-medium text-text-white">
                          {t("editor.media.cover")}
                        </span>
                      )}
                    </span>
                  ))}
              </div>
            )}
            {draft.title.trim() && <p className="text-headline-semibold text-text-primary">{draft.title.trim()}</p>}
            {body ? (
              <p className="whitespace-pre-wrap break-words text-body-regular text-text-primary">{body}</p>
            ) : (
              <p className="text-body-2-regular text-text-tertiary">{t("editor.preview.noBody")}</p>
            )}
            {rules?.thread &&
              draft.thread.map((item, i) => (
                <p
                  key={i}
                  className="whitespace-pre-wrap break-words border-s-2 border-separator-border ps-3 text-body-regular text-text-primary"
                >
                  <span className="me-1 text-caption-1-medium text-text-tertiary">{i + 2}/</span>
                  {item}
                </p>
              ))}
            {listTags.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-caption-1-medium text-text-tertiary">{t("editor.preview.tagField")}</span>
                {listTags.map((tag) => (
                  <Chip key={tag} variant="caption" color="soft">
                    {tag}
                  </Chip>
                ))}
              </div>
            )}
          </div>
        )}
      </Panel>
    </div>
  );
}
