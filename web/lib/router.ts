/**
 * Path matching for the client router. The export has one HTML page (docs/10 §10), so Next's file
 * routes cannot tell `/contents` from `/contents/123`; the route table in
 * `components/banyan/routes.tsx` does, by matching `usePathname()` against patterns written the way
 * docs/10 §3 writes them: `/contents/[id]`.
 */

export type RouteParams = Record<string, string>;

export interface Match<R> {
  route: R;
  params: RouteParams;
}

function segments(path: string): string[] {
  return path.split("/").filter(Boolean);
}

/** Match one pattern; `[name]` captures a single decoded segment. Trailing slashes are ignored. */
export function matchPath(pattern: string, pathname: string): RouteParams | null {
  const want = segments(pattern);
  const got = segments(pathname);
  if (want.length !== got.length) return null;
  const params: RouteParams = {};
  for (let i = 0; i < want.length; i++) {
    const param = /^\[(\w+)\]$/.exec(want[i]);
    if (param) {
      try {
        params[param[1]] = decodeURIComponent(got[i]);
      } catch {
        return null; // A malformed escape is not a route.
      }
    } else if (want[i] !== got[i]) {
      return null;
    }
  }
  return params;
}

/** First match wins, so list literal paths (`/contents/new`) before parameters (`/contents/[id]`). */
export function matchRoute<R extends { path: string }>(routes: readonly R[], pathname: string): Match<R> | null {
  for (const route of routes) {
    const params = matchPath(route.path, pathname);
    if (params) return { route, params };
  }
  return null;
}
