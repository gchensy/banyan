"use client";

import { usePathname } from "next/navigation";
import { useMemo, type ComponentType } from "react";

import { matchRoute, type RouteParams } from "@/lib/router";

import { AppShell } from "./app-shell";
import { AuthGate, PUBLIC_PATHS } from "./auth";
import { AccountScreen } from "./screens/account";
import { AccountAnalyticsScreen } from "./screens/account-analytics";
import { AccountDetailScreen } from "./screens/account-detail";
import { AccountsScreen } from "./screens/accounts";
import { AgentRunsScreen } from "./screens/agent-runs";
import { CalendarScreen } from "./screens/calendar";
import { ChannelsScreen } from "./screens/channels";
import { ContentEditorScreen } from "./screens/content-editor";
import { ContentsScreen } from "./screens/contents";
import { CsvImportsScreen } from "./screens/csv-imports";
import { HistoryAnalyticsScreen } from "./screens/history-analytics";
import { LoginScreen } from "./screens/login";
import { MaterialsScreen } from "./screens/materials";
import { NotFoundScreen } from "./screens/not-found";
import { BookmarksScreen } from "./screens/bookmarks";
import { IdeasScreen } from "./screens/ideas";
import { OverviewScreen } from "./screens/overview";
import { PublishScreen } from "./screens/publish";
import { PublishJobScreen } from "./screens/publish-job";
import { ReportDetailScreen } from "./screens/report-detail";
import { ReportsScreen } from "./screens/reports";
import { AuditScreen } from "./screens/audit";
import { SetupScreen } from "./screens/setup";
import { SignupScreen } from "./screens/signup";
import { TokensScreen } from "./screens/tokens";
import { UsersScreen } from "./screens/users";
import { WebhooksScreen } from "./screens/webhooks";
import { WordlistScreen } from "./screens/wordlist";

export interface ScreenProps {
  params: RouteParams;
}

interface Route {
  /** Written as in docs/10 §3; `[name]` is one path segment. */
  path: string;
  screen: ComponentType<ScreenProps>;
}

/** Every screen of the app. The export has a single page, so this table is the whole URL space. */
export const ROUTES: readonly Route[] = [
  { path: "/login", screen: LoginScreen },
  { path: "/signup", screen: SignupScreen },
  { path: "/setup", screen: SetupScreen },
  { path: "/", screen: OverviewScreen },
  { path: "/contents", screen: ContentsScreen },
  { path: "/contents/[id]", screen: ContentEditorScreen },
  { path: "/calendar", screen: CalendarScreen },
  { path: "/publish", screen: PublishScreen },
  { path: "/publish/[jobId]", screen: PublishJobScreen },
  { path: "/analytics", screen: AccountAnalyticsScreen },
  { path: "/analytics/history", screen: HistoryAnalyticsScreen },
  { path: "/analytics/imports", screen: CsvImportsScreen },
  { path: "/imports", screen: CsvImportsScreen },
  { path: "/reports", screen: ReportsScreen },
  { path: "/reports/[id]", screen: ReportDetailScreen },
  { path: "/ideas", screen: IdeasScreen },
  { path: "/bookmarks", screen: BookmarksScreen },
  { path: "/accounts", screen: AccountsScreen },
  { path: "/accounts/[id]", screen: AccountDetailScreen },
  { path: "/materials", screen: MaterialsScreen },
  { path: "/settings/channels", screen: ChannelsScreen },
  { path: "/settings/webhooks", screen: WebhooksScreen },
  { path: "/settings/tokens", screen: TokensScreen },
  { path: "/settings/agent-runs", screen: AgentRunsScreen },
  { path: "/settings/wordlist", screen: WordlistScreen },
  { path: "/settings/account", screen: AccountScreen },
  { path: "/admin/users", screen: UsersScreen },
  { path: "/admin/audit", screen: AuditScreen },
];

/**
 * Render the screen for the current URL. Read the path from `usePathname()`, never from
 * `useParams()`: the catch-all's params are frozen at the exported root (`slug` is empty) and do not
 * follow `history.pushState`.
 *
 * Public screens (PUBLIC_PATHS) render on their own; every other path, unknown ones included, waits for the auth
 * gate and sits inside the app shell.
 */
export function RouteView() {
  const pathname = usePathname() ?? "/";
  const match = useMemo(() => matchRoute(ROUTES, pathname), [pathname]);
  if (match && PUBLIC_PATHS.has(match.route.path)) {
    const Screen = match.route.screen;
    return <Screen key={pathname} params={match.params} />;
  }
  return (
    <AuthGate>
      <AppShell>
        {match ? (
          // Keyed by path so a screen's local state resets when only its params change (/contents/1 → /2).
          <match.route.screen key={pathname} params={match.params} />
        ) : (
          <NotFoundScreen params={{ path: pathname }} />
        )}
      </AppShell>
    </AuthGate>
  );
}
