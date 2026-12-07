import {
  RiBookmarkLine,
  RiCalendarLine,
  RiDashboardLine,
  RiFileChartLine,
  RiFileList3Line,
  RiGalleryLine,
  RiHistoryLine,
  RiKey2Line,
  RiLightbulbLine,
  RiLineChartLine,
  RiListCheck3,
  RiPlugLine,
  RiRobot2Line,
  RiSendPlaneLine,
  RiShieldKeyholeLine,
  RiTeamLine,
  RiUserSmileLine,
  RiWebhookLine,
} from "@remixicon/react";
import type { ComponentType } from "react";

import type { MessageKey } from "@/lib/i18n/messages";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;

export interface NavItem {
  href: string;
  label: MessageKey;
  icon: IconComponent;
  /** Shown only to administrators; the screen and API still enforce admin access. */
  adminOnly?: boolean;
}

export const NAV: NavItem[] = [
  { href: "/", label: "nav.overview", icon: RiDashboardLine },
  { href: "/contents", label: "nav.contents", icon: RiFileList3Line },
  { href: "/calendar", label: "nav.calendar", icon: RiCalendarLine },
  { href: "/publish", label: "nav.publish", icon: RiSendPlaneLine },
  { href: "/analytics", label: "nav.analytics", icon: RiLineChartLine },
  { href: "/reports", label: "nav.reports", icon: RiFileChartLine },
  { href: "/ideas", label: "nav.ideas", icon: RiLightbulbLine },
  { href: "/bookmarks", label: "nav.bookmarks", icon: RiBookmarkLine },
  { href: "/accounts", label: "nav.accounts", icon: RiUserSmileLine },
  { href: "/materials", label: "nav.materials", icon: RiGalleryLine },
];

/** Settings entries; instance-wide items marked `adminOnly` are shown only to administrators. */
export const SETTINGS_NAV: NavItem[] = [
  { href: "/settings/channels", label: "nav.channels", icon: RiPlugLine },
  { href: "/settings/webhooks", label: "nav.webhooks", icon: RiWebhookLine, adminOnly: true },
  { href: "/settings/tokens", label: "nav.tokens", icon: RiKey2Line },
  { href: "/settings/agent-runs", label: "nav.agentRuns", icon: RiRobot2Line },
  { href: "/settings/wordlist", label: "nav.wordlist", icon: RiListCheck3 },
  { href: "/settings/account", label: "nav.account", icon: RiShieldKeyholeLine },
];

/** The instance, for administrators only; the API refuses members anyway (docs/10 §3). */
export const ADMIN_NAV: NavItem[] = [
  { href: "/admin/users", label: "nav.users", icon: RiTeamLine },
  { href: "/admin/audit", label: "nav.audit", icon: RiHistoryLine },
];

