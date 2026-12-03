"use client";

import { Chip } from "@/components/base/badges/chip";
import { materialFileUrl } from "@/lib/api";
import { aspectLabel, formatBytes, formatDuration } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import type { Material } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { isTextKind, KIND_ICON, kindLabel, licenseWarning } from "./kinds";

export function materialMeta(material: Material): string {
  const parts: string[] = [];
  if (material.width && material.height) {
    parts.push(`${material.width}×${material.height}`, aspectLabel(material.width, material.height));
  }
  if (material.duration_s != null) parts.push(formatDuration(material.duration_s));
  if (material.size_bytes != null) parts.push(formatBytes(material.size_bytes));
  return parts.join(" · ");
}

/** One tile of the library grid: the thumbnail, or the text itself for hooks, tag sets and notes. */
export function MaterialCard({ material, onOpen }: { material: Material; onOpen: () => void }) {
  const { t } = useI18n();
  const Icon = KIND_ICON[material.kind];
  const warning = licenseWarning(material);
  const meta = materialMeta(material);
  return (
    <button
      type="button"
      onClick={onOpen}
      className={cx(
        "group flex min-w-0 flex-col overflow-hidden rounded-2xl border border-border-button-default bg-background-primary-default text-start shadow-xs outline-none",
        "transition-[border-color,box-shadow] duration-150 ease hover:border-border-button-hover hover:shadow-sm",
        "focus-visible:ring-2 focus-visible:ring-border-focus-ring dark:bg-background-secondary-default",
      )}
    >
      <div className="relative flex aspect-[4/3] w-full items-center justify-center overflow-hidden bg-background-tertiary-default">
        {material.has_thumbnail ? (
          <img
            src={materialFileUrl(material.id, "thumb")}
            alt=""
            loading="lazy"
            decoding="async"
            className="size-full object-cover transition-transform duration-200 ease group-hover:scale-[1.02]"
          />
        ) : isTextKind(material.kind) && material.body ? (
          <p
            className={cx(
              "line-clamp-5 size-full overflow-hidden px-3.5 pt-10 pb-3 text-body-2-regular whitespace-pre-line text-text-secondary",
              material.kind === "tagset" && "font-mono text-caption-1-regular",
            )}
          >
            {material.kind === "tagset"
              ? material.body
                  .split("\n")
                  .filter(Boolean)
                  .map((tag) => `#${tag}`)
                  .join("  ")
              : material.body}
          </p>
        ) : (
          <Icon className="size-10 text-foreground-icon-tertiary" aria-hidden />
        )}
        <span className="absolute start-2 top-2 inline-flex items-center gap-1 rounded-md bg-background-primary-default/90 px-1.5 py-0.5 text-caption-1-medium text-text-secondary shadow-xs backdrop-blur-sm">
          <Icon className="size-3.5" aria-hidden />
          {t(kindLabel(material.kind))}
        </span>
        {material.kind === "video" && material.duration_s != null && (
          <span className="absolute end-2 bottom-2 rounded-md bg-black/60 px-1.5 py-0.5 text-caption-1-medium text-white tabular-nums">
            {formatDuration(material.duration_s)}
          </span>
        )}
      </div>
      <div className="flex min-w-0 flex-col gap-1 px-3 py-2.5">
        <span className="truncate text-body-medium text-text-primary">{material.title || t("materials.untitled")}</span>
        {meta && <span className="truncate text-caption-1-regular text-text-tertiary tabular-nums">{meta}</span>}
        {(warning || material.tags.length > 0) && (
          <span className="flex min-w-0 flex-wrap gap-1 pt-0.5">
            {warning && (
              <Chip variant="caption" color={warning === "expired" ? "rose" : "yellow"}>
                {t(warning === "expired" ? "materials.licenseExpired" : "materials.licenseExpiring")}
              </Chip>
            )}
            {material.tags.slice(0, 3).map((tag) => (
              <Chip key={tag} variant="caption" color="neutral" className="max-w-[120px]">
                <span className="truncate">#{tag}</span>
              </Chip>
            ))}
            {material.tags.length > 3 && (
              <span className="text-caption-1-regular text-text-tertiary">+{material.tags.length - 3}</span>
            )}
          </span>
        )}
      </div>
    </button>
  );
}
