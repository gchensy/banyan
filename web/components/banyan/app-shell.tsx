"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef, type ReactNode } from "react";

import { ThemeToggle } from "@/components/application/theme/theme-toggle";
import { Badge } from "@/components/base/badges/badge";
import { useI18n } from "@/lib/i18n/provider";
import { usePendingUsers } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { useCurrentUser } from "./auth";
import { AppLink } from "./link";
import { LocaleToggle } from "./locale-toggle";
import { BanyanMark } from "./logo";
import { ADMIN_NAV, NAV, SETTINGS_NAV, type NavItem } from "./nav";
import { UserMenu } from "./user-menu";

function isActive(href: string, pathname: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

/** Signed-in frame: sidebar (a top bar below lg) and a 1300px content column. */
export function AppShell({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const pathname = usePathname() ?? "/";
  const main = useRef<HTMLElement>(null);
  const { user } = useCurrentUser();
  const isAdmin = user.role === "admin";
  const pending = usePendingUsers(isAdmin);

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
        <nav
          aria-label={t("nav.main")}
          className="flex gap-1 overflow-x-auto lg:-m-1 lg:min-h-0 lg:flex-1 lg:flex-col lg:overflow-y-auto lg:p-1"
        >
          {NAV.map((item) => (
            <NavLink key={item.href} item={item} pathname={pathname} />
          ))}
          {/* Below lg the bar has no room for these; the user menu carries them instead. */}
          <NavSection
            title={t("nav.settings")}
            items={SETTINGS_NAV.filter((item) => !item.adminOnly || isAdmin)}
            pathname={pathname}
          />
          {isAdmin && (
            <NavSection
              title={t("nav.admin")}
              items={ADMIN_NAV}
              pathname={pathname}
              badges={{ "/admin/users": pending.data ?? 0 }}
            />
          )}
        </nav>
        <div className="flex items-center gap-2 lg:flex-col lg:items-stretch lg:border-t lg:border-separator-border lg:pt-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <LocaleToggle className="min-w-0 flex-1" />
            <ThemeToggle appearance="sidebar-segmented" className="shrink-0" />
          </div>
          <UserMenu />
        </div>
      </aside>
      <main ref={main} className="relative flex min-h-0 min-w-0 flex-1 justify-center overflow-y-auto sm:pt-3">
        <div className="flex w-full max-w-[1300px] flex-col gap-4 pb-6">{children}</div>
      </main>
    </div>
  );
}

function NavLink({ item, pathname, badge }: { item: NavItem; pathname: string; badge?: number }) {
  const { t } = useI18n();
  const { href, label, icon: Icon } = item;
  const active = isActive(href, pathname);
  return (
    <AppLink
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
      <span className="min-w-0 flex-1 truncate">{t(label)}</span>
      {badge ? (
        <Badge color="primary">
          {badge}
          <span className="sr-only">{t("nav.pendingBadge", { count: badge })}</span>
        </Badge>
      ) : null}
    </AppLink>
  );
}

function NavSection({
  title,
  items,
  pathname,
  badges = {},
}: {
  title: string;
  items: NavItem[];
  pathname: string;
  badges?: Record<string, number>;
}) {
  return (
    <div role="group" aria-label={title} className="hidden flex-col gap-1 pt-3 lg:flex">
      <span className="px-2 pb-0.5 text-caption-1-medium text-text-tertiary" aria-hidden>
        {title}
      </span>
      {items.map((item) => (
        <NavLink key={item.href} item={item} pathname={pathname} badge={badges[item.href]} />
      ))}
    </div>
  );
}
