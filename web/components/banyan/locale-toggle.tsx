"use client";

import { RiTranslate2 } from "@remixicon/react";

import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { LOCALES, type Locale } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

// Each language names itself, so these stay out of the message tables.
const LABELS: Record<Locale, { short: string; name: string }> = {
  "zh-CN": { short: "中文", name: "简体中文" },
  en: { short: "EN", name: "English" },
};

export function LocaleToggle({ className }: { className?: string }) {
  const { locale, setLocale, t } = useI18n();
  return (
    <SegmentedControl
      aria-label={t("common.language")}
      selectedKeys={new Set([locale])}
      onSelectionChange={(keys) => {
        const value = [...keys][0] as Locale | undefined;
        if (value) setLocale(value);
      }}
      className={cx("w-full [&>button]:flex-1", className)}
    >
      {LOCALES.map((key) => (
        <SegmentedControlItem key={key} id={key} aria-label={LABELS[key].name} lang={key}>
          <span className="flex items-center gap-1.5">
            {key === "zh-CN" && <RiTranslate2 className="size-4" aria-hidden />}
            {LABELS[key].short}
          </span>
        </SegmentedControlItem>
      ))}
    </SegmentedControl>
  );
}
