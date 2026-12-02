"use client";

import { RiArrowRightLine } from "@remixicon/react";

import { ButtonLink } from "@/components/base/buttons/button";
import { useI18n } from "@/lib/i18n/provider";

import { appLink } from "../link";
import { PageHeader, Panel } from "../page";

export function OverviewScreen() {
  const { t } = useI18n();
  return (
    <>
      <PageHeader
        title={t("overview.title")}
        subtitle={t("overview.subtitle")}
        actions={
          <ButtonLink variant="secondary" size="small" trailingIcon={RiArrowRightLine} {...appLink("/contents")}>
            {t("nav.contents")}
          </ButtonLink>
        }
      />
      <Panel>
        <p className="text-body-regular text-text-tertiary">{t("common.soon")}</p>
      </Panel>
    </>
  );
}
