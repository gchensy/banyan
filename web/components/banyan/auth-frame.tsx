"use client";

import type { ReactNode } from "react";

import { ThemeToggle } from "@/components/application/theme/theme-toggle";
import { useI18n } from "@/lib/i18n/provider";

import { LocaleToggle } from "./locale-toggle";
import { BanyanMark } from "./logo";

/** The signed-out frame for /login and /setup: brand, language and theme, and one centred card. */
export function AuthFrame({ title, subtitle, children }: { title: string; subtitle?: ReactNode; children: ReactNode }) {
  const { t } = useI18n();
  return (
    <main className="flex min-h-dvh flex-col bg-background-full px-4 py-4 sm:px-8 sm:py-6">
      <div className="flex items-center justify-between gap-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <BanyanMark />
          <span className="flex min-w-0 flex-col">
            <span className="truncate text-headline-semibold text-text-primary">{t("common.appName")}</span>
            <span className="truncate text-caption-1-regular text-text-tertiary">{t("common.tagline")}</span>
          </span>
        </div>
        <div className="flex items-center gap-2">
          <div className="w-[132px]">
            <LocaleToggle />
          </div>
          <ThemeToggle collapsed />
        </div>
      </div>
      <div className="flex flex-1 items-center justify-center py-10">
        <section className="flex w-full max-w-[420px] flex-col gap-6 rounded-3xl border border-border-button-default bg-background-primary-default p-6 shadow-xs sm:p-8 dark:bg-background-secondary-default">
          <header className="flex flex-col gap-1.5">
            <h1 className="text-title-2-semibold text-text-primary">{title}</h1>
            {subtitle && <p className="text-body-regular text-text-secondary">{subtitle}</p>}
          </header>
          {children}
        </section>
      </div>
    </main>
  );
}
