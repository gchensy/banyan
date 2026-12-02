"use client";

import { usePathname } from "next/navigation";
import { useMemo, type ComponentType } from "react";

import { matchRoute, type RouteParams } from "@/lib/router";

import { ContentEditorScreen } from "./screens/content-editor";
import { ContentsScreen } from "./screens/contents";
import { NotFoundScreen } from "./screens/not-found";
import { OverviewScreen } from "./screens/overview";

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
  { path: "/", screen: OverviewScreen },
  { path: "/contents", screen: ContentsScreen },
  { path: "/contents/[id]", screen: ContentEditorScreen },
];

/**
 * Render the screen for the current URL. Read the path from `usePathname()`, never from
 * `useParams()`: the catch-all's params are frozen at the exported root (`slug` is empty) and do not
 * follow `history.pushState`.
 */
export function RouteView() {
  const pathname = usePathname() ?? "/";
  const match = useMemo(() => matchRoute(ROUTES, pathname), [pathname]);
  if (!match) return <NotFoundScreen params={{ path: pathname }} />;
  const Screen = match.route.screen;
  // Keyed by path so a screen's local state resets when only its params change (/contents/1 → /2).
  return <Screen key={pathname} params={match.params} />;
}
