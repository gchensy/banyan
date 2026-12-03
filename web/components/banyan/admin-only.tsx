"use client";

import { RiDashboardLine, RiLockLine } from "@remixicon/react";
import type { ReactNode } from "react";

import { ButtonLink } from "@/components/base/buttons/button";
import { useI18n } from "@/lib/i18n/provider";

import { useCurrentUser } from "./auth";
import { appLink } from "./link";
import { EmptyState } from "./ui/states";

/**
 * The administrator screens' gate. The API answers members with 403 anyway (docs/09 §2); this only
 * says so plainly instead of showing a failed load.
 */
export function AdminOnly({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const { user } = useCurrentUser();
  if (user.role === "admin") return children;
  return (
    <EmptyState
      icon={RiLockLine}
      title={t("admin.onlyTitle")}
      body={t("admin.onlyBody")}
      action={
        <ButtonLink variant="secondary" size="small" leadingIcon={RiDashboardLine} {...appLink("/")}>
          {t("notFound.home")}
        </ButtonLink>
      }
    />
  );
}
