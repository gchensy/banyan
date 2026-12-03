import type { MessageKey } from "@/lib/i18n/messages";

/**
 * Every action the backend writes to `audit_logs` today (`audit.record(…)` across `services/`), in
 * the order the filter lists them. An action missing here still shows, by its code.
 */
export const AUDIT_ACTIONS = [
  "auth.setup",
  "auth.login",
  "auth.login_failed",
  "auth.signup",
  "user.created",
  "user.updated",
  "user.password_changed",
  "token.created",
  "token.updated",
  "token.revoked",
  "account.created",
  "account.updated",
  "account.deleted",
  "content.created",
  "content.updated",
  "content.deleted",
  "variant.written",
  "variant.approved",
  "variant.unapproved",
  "variant.deleted",
  "publish.created",
  "publish.confirm",
  "publish.auto_submit",
  "publish.success",
  "publish.unknown",
  "publish.manual_done",
  "publish.resolve",
  "publish.cancel",
  "publish.retry",
  "publish.reschedule",
  "metrics.recorded",
  "metrics.deleted",
  "material.created",
  "material.updated",
  "material.deleted",
  "idea.created",
  "idea.updated",
  "idea.deleted",
  "idea.to_content",
  "bookmark.created",
  "bookmark.updated",
  "bookmark.deleted",
  "bookmark.to_idea",
  "wordlist.replaced",
] as const;

export const TARGET_TYPES = [
  "user",
  "api_token",
  "account",
  "content",
  "content_variant",
  "publish_job",
  "publish_target",
  "material",
  "idea",
  "bookmark",
  "wordlist",
] as const;

/** `meta.via`: where the actor came in (actors.py `Via`, plus `cli` from `banyan create-admin`). */
export const VIA: Record<string, MessageKey> = {
  ui: "audit.via.ui",
  api: "audit.via.api",
  mcp: "audit.via.mcp",
  system: "audit.via.system",
  cli: "audit.via.cli",
};
