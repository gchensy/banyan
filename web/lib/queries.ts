"use client";

/**
 * Query keys and the shared reads. Every key carries all of its filter values (docs/10 §5), so a
 * changed filter is a different cache entry and a mutation can invalidate a whole family by prefix.
 */

import { useQuery } from "@tanstack/react-query";

import { api, ApiError, searchParams, type Schemas } from "./api";
import type { Locale } from "./i18n/messages";

export type Me = Schemas["MeOut"];
export type Platform = Schemas["PlatformOut"];
export type Account = Schemas["AccountOut"];
export type Material = Schemas["MaterialOut"];
export type MaterialKind = Material["kind"];
export type License = Material["license"];

export const MATERIAL_KINDS: readonly MaterialKind[] = [
  "image",
  "video",
  "audio",
  "document",
  "hook",
  "tagset",
  "template",
  "note",
];
export const TEXT_KINDS = ["hook", "tagset", "template", "note"] as const;
export type TextKind = (typeof TEXT_KINDS)[number];
export const LICENSES: readonly License[] = ["unknown", "original", "licensed", "cc0"];

export const keys = {
  me: ["auth", "me"] as const,
  setup: ["auth", "setup"] as const,
  platforms: ["platforms"] as const,
  accounts: ["accounts"] as const,
  materials: (filter: MaterialFilter) => ["materials", filter] as const,
  materialsAll: ["materials"] as const,
};

/** The signed-in person, or null when there is no valid session. */
export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async () => {
      try {
        return await api<Me>("/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useSetupState() {
  return useQuery({
    queryKey: keys.setup,
    queryFn: () => api<Schemas["SetupStateOut"]>("/auth/setup"),
    retry: false,
  });
}

/** The capability registry changes only with a new release, so it is fetched once per visit. */
export function usePlatforms() {
  return useQuery({
    queryKey: keys.platforms,
    queryFn: () => api<Platform[]>("/platforms"),
    staleTime: Infinity,
  });
}

export function platformName(platform: Platform | undefined, code: string, locale: Locale): string {
  if (!platform) return code;
  return locale === "zh-CN" ? platform.name_zh : platform.name_en;
}

/** The page size limit of every list endpoint (docs/09 §1). */
const MAX_LIMIT = 100;

/**
 * All of a person's accounts. A page holds at most 100 and accounts are few, so this walks the pages
 * instead of making the account screen paginate.
 */
export function useAccounts() {
  return useQuery({
    queryKey: keys.accounts,
    queryFn: async ({ signal }) => {
      const items: Account[] = [];
      for (let offset = 0; ; offset += MAX_LIMIT) {
        const page = await api<Schemas["Page_AccountOut_"]>(
          `/accounts${searchParams({ limit: MAX_LIMIT, offset })}`,
          { signal },
        );
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) return items;
      }
    },
  });
}

export interface MaterialFilter {
  kind: MaterialKind | null;
  tag: string;
  q: string;
  ratio: string | null;
  license: License | null;
  limit: number;
  offset: number;
}

export function useMaterials(filter: MaterialFilter) {
  return useQuery({
    queryKey: keys.materials(filter),
    queryFn: ({ signal }) =>
      api<Schemas["Page_MaterialOut_"]>(`/materials${searchParams({ ...filter })}`, { signal }),
    placeholderData: (previous) => previous,
  });
}
