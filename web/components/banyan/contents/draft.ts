/**
 * The editor's local copy of a variant. Edits stay here until an explicit save (docs/10 §5); the
 * `base` they started from is kept with them, so the save can say which version it overwrites
 * (`If-Match`) and a change made meanwhile by someone else, or an agent, is never lost silently.
 */

import type { Schemas } from "@/lib/api";
import { parseTags } from "@/lib/format";
import type { Content, Variant } from "@/lib/queries";

export type MediaRole = Schemas["VariantMediaOut"]["role"];

export interface DraftMedia {
  material_id: string;
  role: MediaRole;
  kind: string;
  title: string;
  width: number | null;
  height: number | null;
}

export interface Draft {
  title: string;
  body: string;
  /** As typed: comma-separated, `#` optional. Parsed on save and validation. */
  tags: string;
  /** X: the posts after the first one (`extra.thread`). */
  thread: string[];
  media: DraftMedia[];
}

export interface VariantEdit {
  base: Variant;
  draft: Draft;
}

export function threadOf(extra: Record<string, unknown>): string[] {
  const thread = extra.thread;
  return Array.isArray(thread) ? thread.filter((item): item is string => typeof item === "string") : [];
}

export function draftFrom(variant: Variant): Draft {
  return {
    title: variant.title,
    body: variant.body,
    tags: variant.tags.join(", "),
    thread: threadOf(variant.extra),
    media: variant.media.map(({ material_id, role, kind, title, width, height }) => ({
      material_id,
      role,
      kind,
      title,
      width,
      height,
    })),
  };
}

/**
 * The request body for `PUT` and `validate`. Platform fields other than the thread (`extra`) are kept
 * from the stored variant; an empty thread is left out rather than sent as `[]`.
 */
export function variantInput(draft: Draft, base: Variant): Schemas["VariantIn"] {
  const { thread: _stored, ...extra } = base.extra;
  void _stored;
  const thread = draft.thread;
  return {
    title: draft.title,
    body: draft.body,
    tags: parseTags(draft.tags),
    extra: thread.length ? { ...extra, thread } : extra,
    media: draft.media.map(({ material_id, role }) => ({ material_id, role })),
  };
}

/** True when saving the draft would change nothing. */
export function sameAsBase(draft: Draft, base: Variant): boolean {
  return JSON.stringify(variantInput(draft, base)) === JSON.stringify(variantInput(draftFrom(base), base));
}

/**
 * docs/05 §2: "从母稿生成变体草稿" is a plain copy for the person to adapt; media stay as they are. A
 * platform without titles (an X post, say) keeps whatever title it had rather than gaining one.
 */
export function draftFromMaster(content: Content, current: Draft, usesTitle: boolean): Draft {
  return {
    ...current,
    title: usesTitle ? content.title : current.title,
    body: content.body_md,
    tags: content.topics.join(", "),
  };
}

/** Field by field, for the merge prompt after a version conflict. */
export const MERGE_FIELDS = ["title", "body", "tags", "thread", "media"] as const;
export type MergeField = (typeof MERGE_FIELDS)[number];

export function fieldDiffers(field: MergeField, a: Draft, b: Draft): boolean {
  if (field === "tags") return parseTags(a.tags).join("\n") !== parseTags(b.tags).join("\n");
  if (field === "media") {
    const key = (d: Draft) => JSON.stringify(d.media.map((m) => [m.material_id, m.role]));
    return key(a) !== key(b);
  }
  return JSON.stringify(a[field]) !== JSON.stringify(b[field]);
}
