"use client";

import { Avatar } from "@/components/base/avatar/avatar";
import { Chip } from "@/components/base/badges/chip";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { useSetupState } from "@/lib/queries";

import { useCurrentUser } from "../auth";
import { PageHeader, Panel } from "../page";
import { PasswordForm } from "../settings/password-form";

/** `/settings/account`: signed-in profile summary and password management (`POST /api/v1/auth/password`). */
export function AccountScreen() {
  const { t, locale } = useI18n();
  const { user } = useCurrentUser();
  const desktop = useSetupState().data?.desktop === true;
  const name = user.display_name || user.username;

  return (
    <>
      <PageHeader title={t("account.title")} subtitle={t("account.subtitle")} />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Panel title={t("account.password.title")}>
          <PasswordForm />
        </Panel>
        <Panel title={t("account.profile.title")}>
          <div className="flex items-center gap-3">
            <Avatar size="lg" initials={Array.from(name)[0]?.toUpperCase()} />
            <div className="flex min-w-0 flex-1 flex-col gap-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="truncate text-body-semibold text-text-primary">{name}</span>
                <Chip variant="caption" color={user.role === "admin" ? "blue" : "soft"}>
                  {user.role === "admin" ? t("auth.roleAdmin") : t("auth.roleMember")}
                </Chip>
              </div>
              <span className="truncate text-caption-1-regular text-text-tertiary">@{user.username}</span>
            </div>
          </div>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 border-t border-separator-border pt-3 text-body-2-regular">
            <dt className="text-text-tertiary">{t("fields.email")}</dt>
            <dd className="truncate text-text-primary">{user.email}</dd>
            <dt className="text-text-tertiary">{t("account.profile.joined")}</dt>
            <dd className="text-text-primary">{formatDate(user.created_at, locale)}</dd>
          </dl>
          {!desktop && (
            <p className="border-t border-separator-border pt-3 text-caption-1-regular text-text-secondary">
              {t("account.password.sessionNote")}
            </p>
          )}
        </Panel>
      </div>
    </>
  );
}
