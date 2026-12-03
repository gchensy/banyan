import {
  RiDoubleQuotesL,
  RiFileTextLine,
  RiFilmLine,
  RiHashtag,
  RiImageLine,
  RiLayoutLine,
  RiMusic2Line,
  RiStickyNoteLine,
} from "@remixicon/react";
import type { ComponentType } from "react";

import type { MessageKey } from "@/lib/i18n/messages";
import { daysUntil } from "@/lib/format";
import { TEXT_KINDS, type Material, type MaterialKind, type TextKind } from "@/lib/queries";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;

export const KIND_ICON: Record<MaterialKind, IconComponent> = {
  image: RiImageLine,
  video: RiFilmLine,
  audio: RiMusic2Line,
  document: RiFileTextLine,
  template: RiLayoutLine,
  hook: RiDoubleQuotesL,
  tagset: RiHashtag,
  note: RiStickyNoteLine,
};

export const kindLabel = (kind: MaterialKind): MessageKey => `materials.kind.${kind}`;
export const licenseLabel = (license: Material["license"]): MessageKey => `materials.license.${license}`;

export function isTextKind(kind: MaterialKind | null): kind is TextKind {
  return kind !== null && (TEXT_KINDS as readonly string[]).includes(kind);
}

/** Licences run out; the overview warns 7 days ahead (docs/07 §3), and so does the library. */
export function licenseWarning(material: Material): "expired" | "expiring" | null {
  if (material.license !== "licensed" || !material.license_expires_on) return null;
  const days = daysUntil(material.license_expires_on);
  if (days < 0) return "expired";
  return days <= 7 ? "expiring" : null;
}
