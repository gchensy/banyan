"use client";

import { RiArrowRightSLine } from "@remixicon/react";

import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";
import { directionalIconClass } from "@/utils/directional-icon";

import { AppLink } from "../link";
import { PageHeader, Panel } from "../page";

// Placeholder rows until GET /contents exists (P1 step 5).
const SAMPLE_IDS = ["123", "456", "789"];

export function ContentsScreen() {
  const { t } = useI18n();
  return (
    <>
      <PageHeader title={t("contents.title")} subtitle={t("contents.subtitle")} />
      <Panel>
        <ul className="flex flex-col">
          {SAMPLE_IDS.map((id) => (
            <li key={id}>
              <AppLink
                href={`/contents/${id}`}
                className="flex items-center justify-between rounded-lg px-3 py-2.5 text-body-medium text-text-primary outline-none hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              >
                {t("contents.sample", { id })}
                <RiArrowRightSLine
                  className={cx("size-5 text-foreground-icon-tertiary", directionalIconClass(RiArrowRightSLine))}
                  aria-hidden
                />
              </AppLink>
            </li>
          ))}
        </ul>
      </Panel>
    </>
  );
}
