"use client";

import { RiAddLine, RiCropLine, RiFilterOffLine, RiGalleryLine, RiSearchLine, RiUploadCloud2Line } from "@remixicon/react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { PillTab, PillTabList } from "@/components/base/tabs/pill-tab";
import { materialFileUrl } from "@/lib/api";
import type { Locale } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import {
  LICENSES,
  MATERIAL_KINDS,
  platformName,
  useMaterial,
  useMaterials,
  usePlatforms,
  type License,
  type Material,
  type MaterialFilter,
  type MaterialKind,
  type Platform,
} from "@/lib/queries";
import { useDebounced } from "@/lib/use-debounced";
import { cx } from "@/utils/cx";

import { navigate } from "../link";
import { CropModal } from "../materials/crop-modal";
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

interface RatioPick {
  ratio: string;
  platforms: string[];
}

function readSourceParam(): string | null {
  if (typeof window === "undefined") return null;
  const raw = new URLSearchParams(window.location.search).get("source_material_id")?.trim();
  return raw || null;
}

function writeSourceParam(id: string | null) {
  if (typeof window === "undefined") return;
  const params = new URLSearchParams(window.location.search);
  if (id) params.set("source_material_id", id);
  else params.delete("source_material_id");
  const query = params.toString();
  navigate(`${window.location.pathname}${query ? `?${query}` : ""}`, { replace: true });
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

/** `/materials`: the material library — filter, upload, crop, browse, open one to edit (docs/07, docs/10 §4). */
export function MaterialsScreen() {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const uploads = useUploads();
  const fileInput = useRef<HTMLInputElement>(null);
  const results = useRef<HTMLDivElement>(null);
  const [kind, setKind] = useState<MaterialKind | null>(null);
  const [license, setLicense] = useState<License | null>(null);
  const [ratio, setRatio] = useState<string | null>(null);
  const [sourceMaterialId, setSourceMaterialId] = useState<string | null>(() => readSourceParam());
  const [q, setQ] = useState("");
  const [tag, setTag] = useState("");
  const [open, setOpen] = useState<Material | null>(null);
  const [cropping, setCropping] = useState<Material | null>(null);
  const [writing, setWriting] = useState(false);

  const sourceMaterial = useMaterial(sourceMaterialId);
  const debouncedQ = useDebounced(q.trim());
  const debouncedTag = useDebounced(tag.trim().replace(/^#+/, ""));
  // Ratios only exist for pictures and videos; a text kind makes the ratio filter meaningless.
  const ratioApplies = !isTextKind(kind) && kind !== "audio" && kind !== "document";
  // The page belongs to the filter it was chosen under: a changed filter (the debounced search and tag
  // included) reads as page 1 in the same render, so no request goes out with the old offset.
  const filterKey = JSON.stringify([kind, license, ratioApplies ? ratio : null, sourceMaterialId, debouncedQ, debouncedTag]);
  const [paging, setPaging] = useState({ key: filterKey, page: 1 });
  const page = paging.key === filterKey ? paging.page : 1;
  const setPage = (next: number) => setPaging({ key: filterKey, page: next });
  const filter: MaterialFilter = {
    kind,
    license,
    ratio: ratioApplies ? ratio : null,
    source_material_id: sourceMaterialId,
    q: debouncedQ,
    tag: debouncedTag,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const materials = useMaterials(filter);
  const picks = useMemo(() => ratioPicks(platforms.data ?? [], locale), [platforms.data, locale]);

  function applySourceFilter(id: string | null) {
    setSourceMaterialId(id);
    writeSourceParam(id);
  }

  useEffect(() => {
    const syncFromLocation = () => setSourceMaterialId(readSourceParam());
    window.addEventListener("popstate", syncFromLocation);
    return () => window.removeEventListener("popstate", syncFromLocation);
  }, []);

  // Pasting files anywhere on the screen uploads them (docs/07 §3: drag, choose or paste); not while
  // a dialog is open, where a paste belongs to the field being edited.
  const { add } = uploads;
  const dialogOpen = Boolean(open) || writing || Boolean(cropping);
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

  const filtered = Boolean(kind || license || (ratioApplies && ratio) || sourceMaterialId || debouncedQ || debouncedTag);
  const total = materials.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  function clearFilters() {
    setKind(null);
    setLicense(null);
    setRatio(null);
    applySourceFilter(null);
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
        {sourceMaterialId && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-separator-border bg-background-secondary-default px-3.5 py-2.5">
            <div className="flex min-w-0 items-center gap-2.5">
              {sourceMaterial.data?.has_thumbnail ? (
                <img
                  src={materialFileUrl(sourceMaterial.data.id, "thumb")}
                  alt=""
                  className="size-8 shrink-0 rounded-lg object-cover"
                />
              ) : (
                <RiCropLine className="size-4 shrink-0 text-status-blue-text" aria-hidden />
              )}
              <span className="truncate text-body-2-medium text-text-primary">
                {sourceMaterial.data
                  ? t("materials.provenance.filteringBanner", {
                      title: sourceMaterial.data.title || t("materials.untitled"),
                    })
                  : t("materials.provenance.filteringBannerUnknown")}
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              {sourceMaterial.data && (
                <Button variant="secondary" size="xs" onClick={() => sourceMaterial.data && setOpen(sourceMaterial.data)}>
                  {t("materials.provenance.openSource")}
                </Button>
              )}
              <Button variant="ghost" size="xs" onClick={() => applySourceFilter(null)}>
                {t("materials.provenance.showAll")}
              </Button>
            </div>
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
              <MaterialCard
                key={material.id}
                material={material}
                platforms={platforms.data}
                onOpen={() => setOpen(material)}
                onCrop={() => setCropping(material)}
              />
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

      {open && !cropping && (
        <MaterialDrawer
          key={open.id}
          material={open}
          onClose={() => setOpen(null)}
          onChange={setOpen}
          onCrop={(material) => setCropping(material)}
          onSelectMaterial={setOpen}
          onFilterBySource={(source) => {
            applySourceFilter(source.id);
            setOpen(null);
          }}
          onDeleted={(id) => {
            if (sourceMaterialId === id) applySourceFilter(null);
          }}
        />
      )}
      {cropping && (
        <CropModal
          key={cropping.id}
          material={cropping}
          onClose={() => setCropping(null)}
          onCropped={(created) => {
            setCropping(null);
            setOpen(created);
          }}
        />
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
