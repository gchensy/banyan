"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useCallback, useState, useSyncExternalStore, type ReactNode } from "react";
import { RouterProvider } from "react-aria-components";

import { TemplateCopyProvider } from "@/components/foundations/template-copy/template-copy";
import { translateBoardUI } from "@/lib/i18n/boardui";
import { I18nProvider, useI18n } from "@/lib/i18n/provider";

import { useUnauthenticatedListener } from "./auth";
import { navigate } from "./link";
import { RouteView } from "./routes";
import { Splash } from "./splash";
import { NoticeProvider } from "./ui/notice";

const subscribeNever = () => () => {};

/**
 * False while prerendering and during hydration, true after. The exported index.html is served for
 * every UI path, so whatever it contains was rendered for `/` with no locale, theme or session;
 * rendering the app only in the browser keeps that HTML a splash that nothing has to match.
 */
function useInBrowser(): boolean {
  return useSyncExternalStore(
    subscribeNever,
    () => true,
    () => false,
  );
}

function AuthListener() {
  useUnauthenticatedListener();
  return null;
}

function BoardUICopy({ children }: { children: ReactNode }) {
  const { locale } = useI18n();
  const translate = useCallback((text: string) => translateBoardUI(locale, text), [locale]);
  return <TemplateCopyProvider translate={translate}>{children}</TemplateCopyProvider>;
}

/** The whole client app; `app/[[...slug]]/page.tsx` renders it for every path. */
export function App() {
  const inBrowser = useInBrowser();
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } }),
  );
  if (!inBrowser) return <Splash />;
  return (
    <QueryClientProvider client={client}>
      {/* React Aria links (table rows, menu items with `href`) route through pushState like AppLink. */}
      <RouterProvider navigate={(href) => navigate(href)}>
        <I18nProvider>
          <BoardUICopy>
            <NoticeProvider>
              <AuthListener />
              <RouteView />
            </NoticeProvider>
          </BoardUICopy>
        </I18nProvider>
      </RouterProvider>
    </QueryClientProvider>
  );
}
