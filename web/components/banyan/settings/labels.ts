import type { MessageKey } from "@/lib/i18n/messages";
import type { ApiToken, Scope, UserStatus } from "@/lib/queries";

export const SCOPE_LABEL: Record<Scope, { name: MessageKey; description: MessageKey }> = {
  read: { name: "tokens.scope.read", description: "tokens.scope.readHint" },
  write: { name: "tokens.scope.write", description: "tokens.scope.writeHint" },
  publish: { name: "tokens.scope.publish", description: "tokens.scope.publishHint" },
  admin: { name: "tokens.scope.admin", description: "tokens.scope.adminHint" },
};

export type TokenState = "active" | "expired" | "revoked";

export function tokenState(token: ApiToken, now = Date.now()): TokenState {
  if (token.revoked_at) return "revoked";
  if (token.expires_at && new Date(token.expires_at).getTime() <= now) return "expired";
  return "active";
}

export const TOKEN_STATE: Record<TokenState, { label: MessageKey; color: "lime" | "neutral" | "rose" }> = {
  active: { label: "tokens.state.active", color: "lime" },
  expired: { label: "tokens.state.expired", color: "neutral" },
  revoked: { label: "tokens.state.revoked", color: "rose" },
};

export const USER_STATUS: Record<UserStatus, { label: MessageKey; color: "yellow" | "lime" | "neutral" }> = {
  pending: { label: "users.status.pending", color: "yellow" },
  active: { label: "users.status.active", color: "lime" },
  disabled: { label: "users.status.disabled", color: "neutral" },
};
