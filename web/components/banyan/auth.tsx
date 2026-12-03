"use client";

import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, type ReactNode } from "react";

import { api, onUnauthenticated } from "@/lib/api";
import { keys, useMe, type Me } from "@/lib/queries";

import { navigate } from "./link";
import { Splash } from "./splash";
import { ErrorState } from "./ui/states";

/** Routes that render without a session and outside the app shell (routes.tsx). */
export const PUBLIC_PATHS = new Set(["/login", "/signup", "/setup"]);

/**
 * Where to go after signing in. Only a same-origin path is accepted, so `?next=` cannot send anyone
 * to another site (`//evil.example` and `/\evil.example` are protocol-relative in browsers).
 */
export function safeNext(raw: string | null | undefined): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\")) return "/";
  if (PUBLIC_PATHS.has(raw.split(/[?#]/)[0])) return "/";
  return raw;
}

export function loginHref(next: string): string {
  return next === "/" ? "/login" : `/login?next=${encodeURIComponent(next)}`;
}

/**
 * Drop every cached read except the registry and the auth state, so nothing of one person's data is
 * shown to the next person who signs in in the same tab.
 */
export function forgetUserData(client: QueryClient) {
  client.removeQueries({ predicate: (query) => !["auth", "platforms"].includes(String(query.queryKey[0])) });
}

/** A 401 from any request means the session is gone; the gate below then sends the person to /login. */
export function useUnauthenticatedListener() {
  const client = useQueryClient();
  useEffect(() => onUnauthenticated(() => client.setQueryData(keys.me, null)), [client]);
}

export async function signOut(client: QueryClient) {
  try {
    await api("/auth/logout", { method: "POST" });
  } catch {
    // The session may already be gone; signing out locally is still right.
  }
  navigate("/login", { replace: true });
  client.setQueryData(keys.me, null);
  forgetUserData(client);
}

const CurrentUserContext = createContext<Me | null>(null);

/** The signed-in person; only inside AuthGate. */
export function useCurrentUser(): Me {
  const me = useContext(CurrentUserContext);
  if (!me) throw new Error("useCurrentUser must be used inside AuthGate");
  return me;
}

/**
 * The client-side guard (docs/10 §3): a static export has no middleware, so the shell asks
 * `auth/me` first and sends a signed-out visitor to /login, remembering where they were going. The
 * API stays the real gate; this only spares people a screen of errors.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const me = useMe();
  const signedOut = me.data === null;

  useEffect(() => {
    if (!signedOut) return;
    const { pathname, search } = window.location;
    // Signing out navigates first; by the time this runs the page is already /login.
    if (PUBLIC_PATHS.has(pathname)) return;
    navigate(loginHref(pathname + search), { replace: true });
  }, [signedOut]);

  if (me.isError) {
    return (
      <div className="flex h-dvh items-center justify-center bg-background-full p-6">
        <div className="w-full max-w-[480px]">
          <ErrorState error={me.error} onRetry={() => void me.refetch()} />
        </div>
      </div>
    );
  }
  if (!me.data) return <Splash />;
  return <CurrentUserContext.Provider value={me.data}>{children}</CurrentUserContext.Provider>;
}
