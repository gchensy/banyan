"use client";

import { RiCheckLine, RiFilmLine, RiGalleryLine, RiSearchLine } from "@remixicon/react";
import { useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { PillTab, PillTabList } from "@/components/base/tabs/pill-tab";
import { materialFileUrl } from "@/lib/api";
import { aspectLabel } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { useMaterials, type Material } from "@/lib/queries";
import { useDebounced } from "@/lib/use-debounced";
import { cx } from "@/utils/cx";

import { Modal } from "../ui/modal";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 24;
type Attachable = "image" | "video";

/**
 * Pick images or videos from the material library for a variant (docs/05 §2: `variant_media` refers
 * to the library, it never holds files of its own). Only the kinds the platform takes are offered.
 */
export function MediaPicker({
  kinds,
  exclude,
  single = false,
  title,
  hint,
  onClose,
  onPick,
}: {
  kinds: readonly Attachable[];
  /** Already attached: shown as such, not offered twice. */
  exclude: ReadonlySet<string>;
  /** Choosing a cover takes one image. */
  single?: boolean;
  title: string;
  hint: string;
  onClose: () => void;
  onPick: (materials: Material[]) => void;
}) {
  const { t } = useI18n();
  const [kind, setKind] = useState<Attachable>(kinds[0] ?? "image");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState<Material[]>([]);
  const debouncedQ = useDebounced(q.trim());
  const materials = useMaterials({
    kind,
    q: debouncedQ,
    tag: "",
    ratio: null,
    license: null,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  });
  const totalPages = Math.max(1, Math.ceil((materials.data?.total ?? 0) / PAGE_SIZE));

  function toggle(material: Material) {
    setPicked((previous) => {
      if (previous.some((m) => m.id === material.id)) return previous.filter((m) => m.id !== material.id);
      return single ? [material] : [...previous, material];
    });
  }

  return (
    <Modal isOpen onClose={onClose} title={title} description={hint} wide>
      <div className="flex flex-wrap items-center gap-2">
        {kinds.length > 1 && (
          <PillTabList aria-label={t("fields.kind")}>
            {kinds.map((k) => (
              <PillTab
                key={k}
                variant="gray"
                isSelected={kind === k}
                onSelect={() => {
                  setKind(k);
                  setPage(1);
                }}
              >
                {t(`materials.kind.${k}`)}
              </PillTab>
            ))}
          </PillTabList>
        )}
        <Input
          aria-label={t("materials.search")}
          placeholder={t("materials.search")}
          leadingIcon={RiSearchLine}
          value={q}
          onChange={(value) => {
            setQ(value);
            setPage(1);
          }}
          type="search"
          size="small"
          className="min-w-[200px] flex-1"
        />
      </div>
      {materials.isPending ? (
        <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="aspect-square" />
          ))}
        </div>
      ) : materials.isError ? (
        <ErrorState error={materials.error} onRetry={() => void materials.refetch()} />
      ) : materials.data.items.length === 0 ? (
        <EmptyState
          icon={RiGalleryLine}
          title={t("editor.media.noneTitle")}
          body={t(debouncedQ ? "materials.noMatchBody" : "editor.media.noneBody")}
        />
      ) : (
        <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
          {materials.data.items.map((material) => {
            const attached = exclude.has(material.id);
            const selected = picked.some((m) => m.id === material.id);
            return (
              <button
                key={material.id}
                type="button"
                disabled={attached}
                aria-pressed={selected}
                onClick={() => toggle(material)}
                className={cx(
                  "relative flex flex-col overflow-hidden rounded-xl border bg-background-primary-default text-start outline-none dark:bg-background-tertiary-default",
                  "focus-visible:ring-2 focus-visible:ring-border-focus-ring",
                  selected ? "border-accent-500 ring-2 ring-accent-500" : "border-border-button-default hover:border-border-button-hover",
                  attached && "cursor-not-allowed opacity-50",
                )}
              >
                <span className="flex aspect-square items-center justify-center overflow-hidden bg-background-tertiary-default">
                  {material.has_thumbnail ? (
                    <img src={materialFileUrl(material.id, "thumb")} alt="" className="size-full object-cover" loading="lazy" />
                  ) : (
                    <RiFilmLine className="size-6 text-foreground-icon-tertiary" aria-hidden />
                  )}
                </span>
                <span className="flex flex-col px-2 py-1.5">
                  <span className="truncate text-caption-1-medium text-text-primary">
                    {material.title || t("materials.untitled")}
                  </span>
                  <span className="truncate text-caption-1-regular text-text-tertiary tabular-nums">
                    {attached ? t("editor.media.attached") : aspectLabel(material.width, material.height)}
                  </span>
                </span>
                {selected && (
                  <span className="absolute end-1.5 top-1.5 flex size-5 items-center justify-center rounded-full bg-accent-500 text-text-white">
                    <RiCheckLine className="size-3.5" aria-hidden />
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
      {totalPages > 1 && (
        <Pagination
          page={page}
          totalPages={totalPages}
          onChange={setPage}
          previousLabel={t("common.previous")}
          nextLabel={t("common.next")}
          aria-label={t("common.pagination")}
          className="justify-center"
        />
      )}
      <div className="flex items-center justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          {t("common.cancel")}
        </Button>
        <Button disabled={picked.length === 0} onClick={() => onPick(picked)}>
          {picked.length ? t("editor.media.addCount", { count: picked.length }) : t("editor.media.add")}
        </Button>
      </div>
    </Modal>
  );
}
