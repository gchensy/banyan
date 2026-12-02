"use client";

import { ButtonLink } from "@/components/base/buttons/button";
import { useI18n } from "@/lib/i18n/provider";

import { appLink } from "../link";
import { Panel } from "../page";
import type { ScreenProps } from "../routes";

/**
 * The backend answers every unknown UI path with index.html (docs/09 §1), so a 404 is decided
 * here, by the route table, and the HTTP status stays 200.
 */
export function NotFoundScreen({ params }: ScreenProps) {
  const { t } = useI18n();
  return (
    <Panel className="items-center px-6 py-16 text-center">
      <h1 className="text-title-3-medium text-text-primary">{t("notFound.title")}</h1>
      <p className="text-body-regular text-text-secondary">{t("notFound.body", { path: params.path })}</p>
      <ButtonLink variant="secondary" size="small" {...appLink("/")}>
        {t("notFound.home")}
      </ButtonLink>
    </Panel>
  );
}
