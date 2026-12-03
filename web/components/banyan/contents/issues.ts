/**
 * Person-facing text for validation issues. The backend sends a stable `rule` code and the numbers
 * in `params` (docs/05 §3); the sentence is written here, in the reader's language. `message` is the
 * backend's English fallback, used only for a rule this UI does not know yet.
 */

import type { MessageKey } from "@/lib/i18n/messages";
import type { Issue } from "@/lib/queries";
import type { ContentRules } from "@/lib/rules";

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string;

/** Where an issue points: a field of the variant, and for lists which item. */
export interface IssueTarget {
  field: "title" | "body" | "thread" | "tags" | "media" | "cover" | "other";
  index: number | null;
}

export function issueTarget(issue: Issue): IssueTarget {
  const match = /^(\w+)(?:\[(\d+)\])?$/.exec(issue.path);
  const name = match?.[1] ?? "";
  const index = match?.[2] !== undefined ? Number(match[2]) : null;
  switch (name) {
    case "title":
    case "body":
    case "thread":
    case "tags":
    case "media":
    case "cover":
      return { field: name, index };
    default:
      return { field: "other", index };
  }
}

const KNOWN = new Set([
  "platform",
  "content_type",
  "title_required",
  "title_length",
  "body_required",
  "body_length",
  "body_recommended",
  "thread_unsupported",
  "thread_empty",
  "thread_length",
  "media_kind",
  "media_min",
  "media_max",
  "media_ratio",
  "media_missing",
  "cover_required",
  "cover_unused",
  "cover_ratio",
  "tag_invalid",
  "tag_count",
  "sensitive_word",
  "commercial_word",
]);

function num(value: unknown): number | string {
  return typeof value === "number" || typeof value === "string" ? value : "?";
}

function list(value: unknown, t: Translate): string {
  return Array.isArray(value) ? value.map(String).join(t("common.orSeparator")) : "";
}

/**
 * How to name the attachment at `media[i]`. Paths index the variant's whole media list, cover
 * included (docs/05 §3); the editor shows the cover apart, so it passes a namer that counts the way
 * the person sees the list. Without one: "attachment i + 1".
 */
export type MediaNamer = (index: number) => string;

function kindName(kind: unknown, t: Translate): string {
  return kind === "image" || kind === "video" ? t(`materials.kind.${kind}`) : String(kind ?? "");
}

/** "the title", "the text", "post 3 of the thread": where in the variant an issue was found. */
export function fieldName(target: IssueTarget, t: Translate, mediaName?: MediaNamer): string {
  switch (target.field) {
    case "title":
      return t("issues.field.title");
    case "body":
      return t("issues.field.body");
    case "thread":
      // The thread list holds the replies, so its first item is the second post.
      return target.index === null ? t("issues.field.thread") : t("issues.field.threadItem", { n: target.index + 2 });
    case "tags":
      return t("issues.field.tags");
    case "media":
      if (target.index === null) return t("issues.field.media");
      return mediaName ? mediaName(target.index) : t("issues.field.mediaItem", { n: target.index + 1 });
    case "cover":
      return t("issues.field.cover");
    default:
      return "";
  }
}

export function issueText(
  issue: Issue,
  t: Translate,
  rules: ContentRules | undefined,
  typeName: (type: string) => string,
  mediaName?: MediaNamer,
): string {
  if (!KNOWN.has(issue.rule)) return issue.message;
  const p = issue.params;
  const target = issueTarget(issue);
  const item = fieldName(target, t, mediaName);
  switch (issue.rule) {
    case "content_type":
      return t("issues.content_type", {
        supported: Array.isArray(p.supported) ? p.supported.map((s) => typeName(String(s))).join(t("common.listSeparator")) : "",
      });
    case "title_length":
      return t("issues.title_length", { actual: num(p.actual), max: num(p.max) });
    case "body_length":
      return t(p.counter === "x_weighted" ? "issues.body_length_x" : "issues.body_length", {
        actual: num(p.actual),
        max: num(p.max),
      });
    case "body_recommended":
      return t("issues.body_recommended", { actual: num(p.actual), min: num(p.min), max: num(p.max) });
    case "thread_empty":
      return t("issues.thread_empty", { n: target.index === null ? "?" : target.index + 2 });
    case "thread_length":
      return t("issues.thread_length", {
        n: target.index === null ? "?" : target.index + 2,
        actual: num(p.actual),
        max: num(p.max),
      });
    case "media_kind":
      return t("issues.media_kind", {
        item,
        kind: kindName(p.kind, t),
        kinds: (Array.isArray(p.allowed) ? p.allowed : (rules?.media_kinds ?? []))
          .map((kind) => kindName(kind, t))
          .join(t("common.orSeparator")),
      });
    case "media_min":
      return t(rules?.media_kinds.length === 1 && rules.media_kinds[0] === "video" ? "issues.media_min_video" : "issues.media_min", {
        min: num(p.min),
        actual: num(p.actual),
      });
    case "media_max":
      return t("issues.media_max", { max: num(p.max), actual: num(p.actual) });
    case "media_ratio":
      return t("issues.media_ratio", { item, width: num(p.width), height: num(p.height), expected: list(p.expected, t) });
    case "media_missing":
      return t("issues.media_missing", { item });
    case "cover_ratio":
      return t("issues.cover_ratio", { width: num(p.width), height: num(p.height), expected: list(p.expected, t) });
    case "tag_invalid":
      return t("issues.tag_invalid", { tag: String(p.tag ?? "") });
    case "tag_count":
      return t("issues.tag_count", { actual: num(p.actual), max: num(p.max) });
    case "sensitive_word":
    case "commercial_word":
      return t(issue.rule === "sensitive_word" ? "issues.sensitive_word" : "issues.commercial_word", {
        term: String(p.term ?? ""),
        field: item,
      });
    default:
      return t(`issues.${issue.rule}` as MessageKey);
  }
}

/** Name attachments the way the editor lists them: the cover by itself, the others counted 1, 2, … */
export function mediaNamer(media: readonly { role: string }[], t: Translate): MediaNamer {
  return (index) => {
    if (media[index]?.role === "cover") return t("issues.field.cover");
    const n = media.slice(0, index + 1).filter((m) => m.role !== "cover").length;
    return t("issues.field.mediaItem", { n: n || index + 1 });
  };
}
