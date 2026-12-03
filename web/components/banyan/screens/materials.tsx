"use client";

import { RiAddLine, RiFilterOffLine, RiGalleryLine, RiSearchLine, RiUploadCloud2Line } from "@remixicon/react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { PillTab, PillTabList } from "@/components/base/tabs/pill-tab";
import type { Locale } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  LICENSES,
  MATERIAL_KINDS,
  platformName,
  useMaterials,
  usePlatforms,
  type License,
  type Material,
  type MaterialFilter,
  type MaterialKind,
  type Platform,
} from "@/lib/queries";
import { cx } from "@/utils/cx";

import { isTextKind, kindLabel, licenseLabel } from "../materials/kinds";
import { MaterialCard } from "../materials/material-card";
import { MaterialDrawer } from "../materials/material-drawer";
import { TextMaterialForm } from "../materials/text-material-form";
import { UploadPanel, useUploads } from "../materials/upload";
import { PageHeader } from "../page";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 24;
const ALL = "all";

/** Typing in a search box should not fire a request per keystroke. */
function useDebounced<T>(value: T, ms = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

interface RatioPick {
  ratio: string;
  platforms: string[];
}

/**
 * Quick picks for the aspect-ratio filter, from the registry's media and cover hints (docs/07 §4:
 * "3:4 适合小红书"). A new platform or hint in the registry shows up here without a UI change.
 */
function ratioPicks(platforms: Platform[], locale: Locale): RatioPick[] {
  const byRatio = new Map<string, Set<string>>();
  for (const platform of platforms) {
    for (const rules of Object.values(platform.content_types)) {
      for (const ratio of [...rules.media_ratio_hint, ...rules.cover_ratio_hint]) {
        const names = byRatio.get(ratio) ?? new Set<string>();
        names.add(platformName(platform, platform.code, locale));
        byRatio.set(ratio, names);
      }
    }
  }
  return [...byRatio.entries()].map(([ratio, names]) => ({ ratio, platforms: [...names] }));
}

/** `/materials`: the material library — filter, upload, browse, open one to edit (docs/07, docs/10 §4). */
export function MaterialsScreen() {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const uploads = useUploads();
  const fileInput = useRef<HTMLInputElement>(null);
  const results = useRef<HTMLDivElement>(null);
  const [kind, setKind] = useState<MaterialKind | null>(null);
  const [license, setLicense] = useState<License | null>(null);
  const [ratio, setRatio] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [tag, setTag] = useState("");
  const [open, setOpen] = useState<Material | null>(null);
  const [writing, setWriting] = useState(false);

  const debouncedQ = useDebounced(q.trim());
  const debouncedTag = useDebounced(tag.trim().replace(/^#+/, ""));
  // Ratios only exist for pictures and videos; a text kind makes the ratio filter meaningless.
  const ratioApplies = !isTextKind(kind) && kind !== "audio" && kind !== "document";
  // The page belongs to the filter it was chosen under: a changed filter (the debounced search and tag
  // included) reads as page 1 in the same render, so no request goes out with the old offset.
  const filterKey = JSON.stringify([kind, license, ratioApplies ? ratio : null, debouncedQ, debouncedTag]);
  const [paging, setPaging] = useState({ key: filterKey, page: 1 });
  const page = paging.key === filterKey ? paging.page : 1;
  const setPage = (next: number) => setPaging({ key: filterKey, page: next });
  const filter: MaterialFilter = {
    kind,
    license,
    ratio: ratioApplies ? ratio : null,
    q: debouncedQ,
    tag: debouncedTag,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const materials = useMaterials(filter);
  const picks = useMemo(() => ratioPicks(platforms.data ?? [], locale), [platforms.data, locale]);

  // Pasting files anywhere on the screen uploads them (docs/07 §3: drag, choose or paste); not while
  // a dialog is open, where a paste belongs to the field being edited.
  const { add } = uploads;
  const dialogOpen = Boolean(open) || writing;
  useEffect(() => {
    if (dialogOpen) return;
    function onPaste(event: ClipboardEvent) {
      const files = event.clipboardData?.files;
      if (!files?.length) return;
      event.preventDefault();
      add(files, { tags: "", license: "unknown" });
    }
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [add, dialogOpen]);

  const filtered = Boolean(kind || license || (ratioApplies && ratio) || debouncedQ || debouncedTag);
  const total = materials.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  function clearFilters() {
    setKind(null);
    setLicense(null);
    setRatio(null);
    setQ("");
    setTag("");
  }

  return (
    <>
      <PageHeader
        title={t("materials.title")}
        subtitle={t("materials.subtitle")}
        actions={
          <>
            <Button variant="secondary" size="small" leadingIcon={RiAddLine} onClick={() => setWriting(true)}>
              {t("materials.text.new")}
            </Button>
            <Button size="small" leadingIcon={RiUploadCloud2Line} onClick={() => fileInput.current?.click()}>
              {t("materials.upload.button")}
            </Button>
          </>
        }
      />

      <UploadPanel uploads={uploads} inputRef={fileInput} onOpen={setOpen} />

      <section aria-label={t("materials.filters")} className="flex flex-col gap-3 px-1">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))]">
          <Input
            aria-label={t("materials.search")}
            placeholder={t("materials.search")}
            leadingIcon={RiSearchLine}
            value={q}
            onChange={setQ}
            type="search"
            size="small"
          />
          <SelectField
            size="sm"
            value={kind ?? ALL}
            onChange={(value) => setKind(value === ALL ? null : (value as MaterialKind))}
            options={[
              { id: ALL, label: t("materials.allKinds") },
              ...MATERIAL_KINDS.map((id) => ({ id, label: t(kindLabel(id)) })),
            ]}
          />
          <SelectField
            size="sm"
            value={license ?? ALL}
            onChange={(value) => setLicense(value === ALL ? null : (value as License))}
            options={[
              { id: ALL, label: t("materials.allLicenses") },
              ...LICENSES.map((id) => ({ id, label: t(licenseLabel(id)) })),
            ]}
          />
          <Input
            aria-label={t("materials.tagFilter")}
            placeholder={t("materials.tagFilter")}
            value={tag}
            onChange={setTag}
            size="small"
          />
        </div>
        {ratioApplies && picks.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-caption-1-medium text-text-tertiary">{t("materials.ratio")}</span>
            <PillTabList aria-label={t("materials.ratio")} className="flex-wrap">
              <PillTab variant="gray" isSelected={ratio === null} onSelect={() => setRatio(null)}>
                {t("materials.anyRatio")}
              </PillTab>
              {picks.map((pick) => (
                <PillTab
                  key={pick.ratio}
                  variant="gray"
                  isSelected={ratio === pick.ratio}
                  onSelect={() => setRatio(ratio === pick.ratio ? null : pick.ratio)}
                >
                  <span className="tabular-nums">{pick.ratio}</span>
                  <span className="text-caption-1-regular text-text-tertiary">
                    {" · "}
                    {pick.platforms.join(t("common.listSeparator"))}
                  </span>
                </PillTab>
              ))}
            </PillTabList>
          </div>
        )}
      </section>

      {materials.isPending ? (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-6">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="aspect-[4/5]" />
          ))}
        </div>
      ) : materials.isError ? (
        <ErrorState error={materials.error} onRetry={() => void materials.refetch()} />
      ) : materials.data.items.length === 0 ? (
        filtered ? (
          <EmptyState
            icon={RiFilterOffLine}
            title={t("materials.noMatchTitle")}
            body={t("materials.noMatchBody")}
            action={
              <Button variant="secondary" size="small" onClick={clearFilters}>
                {t("materials.clearFilters")}
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={RiGalleryLine}
            title={t("materials.emptyTitle")}
            body={t("materials.emptyBody")}
            action={
              <Button size="small" leadingIcon={RiUploadCloud2Line} onClick={() => fileInput.current?.click()}>
                {t("materials.upload.first")}
              </Button>
            }
          />
        )
      ) : (
        <>
          <div ref={results} className="flex scroll-mt-3 items-center justify-between px-1">
            <span className="text-caption-1-medium text-text-tertiary" aria-live="polite">
              {t("materials.count", { count: total })}
            </span>
          </div>
          <div
            className={cx(
              "grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-6",
              materials.isPlaceholderData && "opacity-60 transition-opacity",
            )}
          >
            {materials.data.items.map((material) => (
              <MaterialCard key={material.id} material={material} onOpen={() => setOpen(material)} />
            ))}
          </div>
          {totalPages > 1 && (
            <Pagination
              page={page}
              totalPages={totalPages}
              onChange={(next) => {
                setPage(next);
                results.current?.scrollIntoView({ block: "start", behavior: "smooth" });
              }}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="justify-center"
            />
          )}
        </>
      )}

      {open && (
        <MaterialDrawer key={open.id} material={open} onClose={() => setOpen(null)} onChange={setOpen} />
      )}
      {writing && (
        <TextMaterialForm
          initialKind={isTextKind(kind) ? kind : "hook"}
          onClose={() => setWriting(false)}
          onCreated={(material) => {
            setWriting(false);
            setOpen(material);
          }}
        />
      )}
    </>
  );
}
