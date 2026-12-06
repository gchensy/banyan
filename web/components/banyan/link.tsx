"use client";

import type { AnchorHTMLAttributes, MouseEvent } from "react";

/** Fired on same-document navigation so screens synced with query params stay up to date. */
export const NAVIGATE_EVENT = "banyan:navigate";

/**
 * Navigate inside the app without a page load. Next syncs `usePathname()` with the native
 * `history.pushState`, so the route table re-renders and nothing is fetched.
 *
 * Do not use `<Link>` or `router.push()` for in-app paths: they fetch the target's RSC payload,
 * which the export only has for `/`, and fall back to a full page load (docs/10 §10).
 */
export function navigate(href: string, { replace = false }: { replace?: boolean } = {}) {
  if (replace) window.history.replaceState(null, "", href);
  else window.history.pushState(null, "", href);
  window.dispatchEvent(new Event(NAVIGATE_EVENT));
}

/**
 * `href` plus a click handler that routes client-side on a plain left click, for any component
 * that renders an `<a>` (BoardUI's `ButtonLink`, `IconLinkButton`). Modified clicks and other
 * targets keep the browser's behaviour, so open-in-new-tab still works.
 */
export function appLink(href: string, target?: string) {
  return {
    href,
    onClick(event: MouseEvent<HTMLAnchorElement>) {
      const modified = event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
      if (event.defaultPrevented || event.button !== 0 || modified || (target && target !== "_self")) return;
      event.preventDefault();
      if (href !== window.location.pathname + window.location.search) navigate(href);
    },
  };
}

export type AppLinkProps = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href"> & { href: string };

export function AppLink({ href, onClick, target, ...props }: AppLinkProps) {
  const link = appLink(href, target);
  return (
    <a
      {...props}
      href={href}
      target={target}
      onClick={(event) => {
        onClick?.(event);
        link.onClick(event);
      }}
    />
  );
}
