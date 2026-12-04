/**
 * Why a target failed or is unknown, in the reader's language. The backend sends `error_code` and
 * `error_params` (docs/09 §2); `error` is its English fallback, shown only for a code this UI does
 * not know yet. With several reasons at once, `error_params.problems` lists every one.
 */

import type { MessageKey } from "@/lib/i18n/messages";

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string;

export interface TargetError {
  error: string | null;
  error_code: string | null;
  error_params: Record<string, unknown> | null;
}

/** Mid-sentence words for the account's state ("the account is expired"), not the list's labels. */
const ACCOUNT_STATUS: Record<string, MessageKey> = {
  active: "targetErrors.status.active",
  expiring: "targetErrors.status.expiring",
  expired: "targetErrors.status.expired",
  disabled: "targetErrors.status.disabled",
};

const CAUSES = new Set(["timeout", "broken_off", "worker_stopped", "no_answer"]);

/** Blocking validation rules, named briefly (the editor has the full sentences). */
const RULES = new Set([
  "platform",
  "content_type",
  "title_required",
  "title_length",
  "body_required",
  "body_length",
  "thread_unsupported",
  "thread_empty",
  "thread_length",
  "media_kind",
  "media_min",
  "media_max",
  "media_missing",
  "cover_required",
  "tag_invalid",
]);

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : [];
}

function one(code: string, params: Record<string, unknown>, t: Translate): string | null {
  const sep = t("common.listSeparator");
  switch (code) {
    case "ACCOUNT_INACTIVE": {
      const status = ACCOUNT_STATUS[String(params.status)];
      return t("targetErrors.ACCOUNT_INACTIVE", { status: status ? t(status) : String(params.status ?? "") });
    }
    case "CHANNEL_DISABLED":
    case "CHANNEL_DOWN":
    case "EXTENSION_OFFLINE":
    case "CONTENT_DELETED":
    case "NOT_PUBLISHED":
      return t(`targetErrors.${code}`);
    case "VALIDATION_FAILED":
      return t("targetErrors.VALIDATION_FAILED", {
        rules: strings(params.rules)
          .map((rule) => (RULES.has(rule) ? t(`targetErrors.rule.${rule}` as MessageKey) : rule))
          .join(sep),
      });
    case "MEDIA_MISSING":
      return t("targetErrors.MEDIA_MISSING", { titles: strings(params.titles).join(sep) });
    case "DUPLICATE_POST":
      return t("targetErrors.DUPLICATE_POST", { days: typeof params.days === "number" ? params.days : 30 });
    case "PREFILL_FAILED":
    case "CHANNEL_REFUSED":
      return t(`targetErrors.${code}`, { error: String(params.error ?? "") });
    case "CHANNEL_UNAVAILABLE":
      return t("targetErrors.CHANNEL_UNAVAILABLE", { kind: String(params.kind ?? "") });
    case "OUTCOME_UNKNOWN": {
      const cause = String(params.cause ?? "");
      return CAUSES.has(cause)
        ? t(`targetErrors.cause.${cause}` as MessageKey)
        : t("targetErrors.OUTCOME_UNKNOWN");
    }
    default:
      return null;
  }
}

/** Every reason, one per line; null when there is nothing to say. */
export function targetErrorLines(target: TargetError, t: Translate): string[] {
  if (!target.error_code) return target.error ? [target.error] : [];
  const params = target.error_params ?? {};
  const problems = Array.isArray(params.problems)
    ? (params.problems as { code?: unknown; params?: unknown }[])
    : [{ code: target.error_code, params }];
  const lines = problems.map((p) =>
    typeof p.code === "string" ? one(p.code, (p.params as Record<string, unknown>) ?? {}, t) : null,
  );
  // A code this UI does not know yet: the backend's English is better than nothing.
  if (lines.some((line) => line === null)) return target.error ? [target.error] : [];
  return lines as string[];
}

export function targetErrorText(target: TargetError, t: Translate): string {
  return targetErrorLines(target, t).join(t("common.listSeparator"));
}
