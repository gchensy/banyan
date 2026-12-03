"use client";

import {
  RiBookmarkLine,
  RiDashboardLine,
  RiFileList3Line,
  RiGalleryLine,
  RiLightbulbLine,
  RiSendPlaneLine,
  RiUserSmileLine,
} from "@remixicon/react";
import { usePathname } from "next/navigation";
import { useEffect, useRef, type ComponentType, type ReactNode } from "react";

import { ThemeToggle } from "@/components/application/theme/theme-toggle";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

import { AppLink } from "./link";
import { LocaleToggle } from "./locale-toggle";
import { BanyanMark } from "./logo";
import { UserMenu } from "./user-menu";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;

const NAV: { href: string; label: MessageKey; icon: IconComponent }[] = [
  { href: "/", label: "nav.overview", icon: RiDashboardLine },
  { href: "/contents", label: "nav.contents", icon: RiFileList3Line },
  { href: "/publish", label: "nav.publish", icon: RiSendPlaneLine },
  { href: "/ideas", label: "nav.ideas", icon: RiLightbulbLine },
  { href: "/bookmarks", label: "nav.bookmarks", icon: RiBookmarkLine },
  { href: "/accounts", label: "nav.accounts", icon: RiUserSmileLine },
  { href: "/materials", label: "nav.materials", icon: RiGalleryLine },
];

function isActive(href: string, pathname: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

/** Signed-in frame: sidebar (a top bar below lg) and a 1300px content column. */
export function AppShell({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const pathname = usePathname() ?? "/";
  const main = useRef<HTMLElement>(null);

  // The page never reloads between screens, so the content column keeps its scroll unless reset.
  useEffect(() => {
    main.current?.scrollTo({ top: 0 });
  }, [pathname]);

  return (
    <div className="flex h-dvh w-full flex-col gap-3 overflow-hidden bg-background-full p-3 lg:flex-row lg:gap-4">
      <aside className="flex shrink-0 flex-col gap-4 rounded-2xl bg-background-secondary-default p-3 lg:w-60">
        <AppLink href="/" className="flex min-w-0 items-center gap-2.5 rounded-lg p-1 outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring">
          <BanyanMark />
          <span className="flex min-w-0 flex-col">
            <span className="truncate text-headline-semibold text-text-primary">{t("common.appName")}</span>
            <span className="truncate text-caption-1-regular text-text-tertiary">{t("common.tagline")}</span>
          </span>
        </AppLink>
        <nav aria-label={t("nav.main")} className="flex gap-1 overflow-x-auto lg:flex-1 lg:flex-col lg:overflow-visible">
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = isActive(href, pathname);
            return (
              <AppLink
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={cx(
                  "flex shrink-0 items-center gap-2 rounded-2lg px-2 py-1.5 text-body-medium outline-none",
                  "transition-colors duration-150 ease focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                  active
                    ? "bg-background-primary-default text-text-primary shadow-xs"
                    : "text-text-secondary hover:bg-background-secondary-hover hover:text-text-primary",
                )}
              >
                <Icon className="size-5 shrink-0 text-foreground-icon-secondary" aria-hidden />
                {t(label)}
              </AppLink>
            );
          })}
        </nav>
        <div className="flex items-center gap-2 lg:flex-col lg:items-stretch">
          <LocaleToggle />
          <ThemeToggle appearance="sidebar-segmented" />
          <UserMenu />
        </div>
      </aside>
      <main ref={main} className="relative flex min-h-0 min-w-0 flex-1 justify-center overflow-y-auto sm:pt-3">
        <div className="flex w-full max-w-[1300px] flex-col gap-4 pb-6">{children}</div>
      </main>
    </div>
  );
}
