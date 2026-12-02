"use client";

import { RiArrowLeftLine } from "@remixicon/react";

import { ButtonLink } from "@/components/base/buttons/button";
import { useI18n } from "@/lib/i18n/provider";

import { appLink } from "../link";
import { PageHeader, Panel } from "../page";
import type { ScreenProps } from "../routes";

/** `/contents/[id]`: the three-column editor (docs/10 §4). A shell for now; it proves the deep link. */
export function ContentEditorScreen({ params }: ScreenProps) {
  const { t } = useI18n();
  return (
    <>
      <PageHeader
        title={t("editor.title", { id: params.id })}
        subtitle={t("editor.subtitle")}
        actions={
          <ButtonLink variant="secondary" size="small" leadingIcon={RiArrowLeftLine} {...appLink("/contents")}>
            {t("common.back")}
          </ButtonLink>
        }
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Panel title={t("editor.master")}>
          <p className="text-body-regular text-text-tertiary">{t("common.soon")}</p>
        </Panel>
        <Panel title={t("editor.variants")}>
          <p className="text-body-regular text-text-tertiary">{t("common.soon")}</p>
        </Panel>
        <Panel title={t("editor.checks")}>
          <p className="text-body-regular text-text-tertiary">{t("common.soon")}</p>
        </Panel>
      </div>
    </>
  );
}
