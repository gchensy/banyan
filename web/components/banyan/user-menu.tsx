"use client";

import { RiLogoutBoxRLine, RiMore2Line } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { Avatar } from "@/components/base/avatar/avatar";
import { Dropdown, DropdownDivider, DropdownItem, DropdownPopover, DropdownTrigger } from "@/components/base/dropdown/dropdown";
import { useI18n } from "@/lib/i18n/provider";

import { signOut, useCurrentUser } from "./auth";
import { navigate } from "./link";
import { ADMIN_NAV, SETTINGS_NAV } from "./nav";

/**
 * The signed-in person at the foot of the sidebar, with sign-out. Below lg the sidebar is a top bar
 * without the settings section, so the menu carries those entries there.
 */
export function UserMenu() {
  const { t } = useI18n();
  const client = useQueryClient();
  const { user } = useCurrentUser();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const name = user.display_name || user.username;
  return (
    <Dropdown isOpen={open} onOpenChange={setOpen}>
      <DropdownTrigger
        aria-label={t("auth.userMenu")}
        className="flex min-w-0 items-center gap-2 rounded-2lg p-1.5 text-start hover:bg-background-secondary-hover lg:w-full"
      >
        <Avatar size="md" initials={Array.from(name)[0]?.toUpperCase()} />
        <span className="hidden min-w-0 flex-1 flex-col lg:flex">
          <span className="truncate text-body-medium text-text-primary">{name}</span>
          <span className="truncate text-caption-1-regular text-text-tertiary">
            {user.role === "admin" ? t("auth.roleAdmin") : t("auth.roleMember")} · @{user.username}
          </span>
        </span>
        <RiMore2Line className="hidden size-4 shrink-0 text-foreground-icon-tertiary lg:block" aria-hidden />
      </DropdownTrigger>
      <DropdownPopover aria-label={t("auth.userMenu")} placement="top start">
        {[...SETTINGS_NAV, ...(user.role === "admin" ? ADMIN_NAV : [])].map(({ href, label, icon: Icon }) => (
          <DropdownItem
            key={href}
            selected={pathname === href}
            className="lg:hidden"
            onSelect={() => {
              setOpen(false);
              navigate(href);
            }}
          >
            <Icon className="size-5 text-foreground-icon-secondary" aria-hidden />
            {t(label)}
          </DropdownItem>
        ))}
        <DropdownDivider className="lg:hidden" />
        <DropdownItem
          onSelect={() => {
            setOpen(false);
            void signOut(client);
          }}
        >
          <RiLogoutBoxRLine className="size-5 text-foreground-icon-secondary" aria-hidden />
          {t("auth.signOut")}
        </DropdownItem>
      </DropdownPopover>
    </Dropdown>
  );
}
