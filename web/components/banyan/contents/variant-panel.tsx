"use client";

import {
  RiAddLine,
  RiArrowDownLine,
  RiArrowUpLine,
  RiCloseLine,
  RiDeleteBinLine,
  RiErrorWarningLine,
  RiFileCopyLine,
  RiFilmLine,
  RiGitMergeLine,
  RiImageAddLine,
  RiMore2Fill,
  RiRefreshLine,
  RiSave3Line,
} from "@remixicon/react";
import { useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { Dropdown, DropdownItem, DropdownPopover, DropdownTrigger } from "@/components/base/dropdown/dropdown";
import { Input } from "@/components/base/input/input";
import { Kbd } from "@/components/base/kbd/kbd";
import { Textarea } from "@/components/base/textarea/textarea";
import { materialFileUrl } from "@/lib/api";
import { aspectLabel } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import type { Issue, Material, Variant } from "@/lib/queries";
import { countText, plainLength, type ContentRules } from "@/lib/rules";
import { cx } from "@/utils/cx";

import { FormError } from "../ui/form-error";
import { CountBar } from "./count-bar";
import type { Draft, DraftMedia } from "./draft";
import { issueTarget, issueText } from "./issues";
import { MediaPicker } from "./media-picker";

/** Elements an issue in the checks column can scroll to and focus. */
export type FieldRefs = Map<string, HTMLElement | null>;

/** Covers first, then the attachments in order: one list, so a save keeps the order people see. */
function arrange(media: DraftMedia[]): DraftMedia[] {
  return [...media.filter((m) => m.role === "cover"), ...media.filter((m) => m.role !== "cover")];
}

function toDraftMedia(material: Material, role: DraftMedia["role"]): DraftMedia {
  return {
    material_id: material.id,
    role,
    kind: material.kind,
    title: material.title,
    width: material.width,
    height: material.height,
  };
}

/** The middle column: one platform's variant, edited locally until saved (docs/05 §2, docs/10 §4). */
export function VariantPanel({
  variant,
  draft,
  dirty,
  stale,
  rules,
  issues,
  bodyCount,
  saving,
  error,
  refs,
  typeName,
  onChange,
  onSave,
  onCopyMaster,
  onRemove,
  onMerge,
  onDiscard,
}: {
  variant: Variant;
  draft: Draft;
  dirty: boolean;
  /** Changed elsewhere since this draft was started from it. */
  stale: boolean;
  rules: ContentRules | undefined;
  issues: Issue[];
  /** The body's length the platform's way, tags included. */
  bodyCount: number;
  saving: boolean;
  error: string | null;
  refs: FieldRefs;
  typeName: (type: string) => string;
  onChange: (update: (draft: Draft) => Draft) => void;
  onSave: () => void;
  onCopyMaster: () => void;
  onRemove: () => void;
  onMerge: () => void;
  onDiscard: () => void;
}) {
  const { t } = useI18n();
  const [picking, setPicking] = useState<"media" | "cover" | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const blocks = (field: string, index?: number) =>
    issues.some((issue) => {
      if (issue.level !== "block") return false;
      const target = issueTarget(issue);
      return target.field === field && (index === undefined || target.index === index);
    });
  const usesTitle = Boolean(rules && (rules.title_required || rules.title_max !== null)) || draft.title !== "";
  const kinds = (rules?.media_kinds ?? ["image"]).filter((k): k is "image" | "video" => k === "image" || k === "video");
  const covers = draft.media.filter((m) => m.role === "cover");
  const attached = draft.media.filter((m) => m.role !== "cover");
  const usesCover = rules ? rules.cover !== null : false;
  const register = (key: string) => (element: HTMLElement | null) => {
    refs.set(key, element);
  };

  function setMedia(next: DraftMedia[]) {
    onChange((d) => ({ ...d, media: arrange(next) }));
  }

  function move(index: number, delta: number) {
    const list = [...attached];
    const [item] = list.splice(index, 1);
    list.splice(index + delta, 0, item);
    setMedia([...covers, ...list]);
  }

  function mediaIssues(item: DraftMedia, attachedIndex: number | null, overallIndex: number): Issue[] {
    return issues.filter((issue) => {
      const target = issueTarget(issue);
      if (item.role === "cover") return target.field === "cover" && issue.rule !== "cover_required";
      if (target.field !== "media" || target.index === null) return false;
      // `media_missing` counts every attachment; the kind and ratio rules count non-cover ones only.
      return issue.rule === "media_missing" ? target.index === overallIndex : target.index === attachedIndex;
    });
  }

  function renderMedia(item: DraftMedia, attachedIndex: number | null) {
    const overallIndex = draft.media.indexOf(item);
    const own = mediaIssues(item, attachedIndex, overallIndex);
    return (
      <li
        key={`${item.material_id}-${item.role}`}
        className="flex items-start gap-3 rounded-xl bg-background-primary-default p-2 shadow-xs dark:bg-background-tertiary-default"
      >
        <span className="flex size-14 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-background-tertiary-default">
          {item.kind === "image" ? (
            <img src={materialFileUrl(item.material_id, "thumb")} alt="" className="size-full object-cover" />
          ) : (
            <RiFilmLine className="size-5 text-foreground-icon-tertiary" aria-hidden />
          )}
        </span>
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="truncate text-body-2-medium text-text-primary">{item.title || t("materials.untitled")}</span>
          <span className="text-caption-1-regular text-text-tertiary tabular-nums">
            {[
              t(`materials.kind.${item.kind === "video" ? "video" : "image"}`),
              item.width && item.height ? `${item.width}×${item.height} · ${aspectLabel(item.width, item.height)}` : "",
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
          {own.map((issue, i) => (
            <span
              key={i}
              className={cx(
                "text-caption-1-medium",
                issue.level === "block" ? "text-text-error-primary" : "text-status-yellow-text",
              )}
            >
              {issueText(issue, t, rules, typeName)}
            </span>
          ))}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {attachedIndex !== null && (
            <>
              <IconButton
                size="small"
                icon={RiArrowUpLine}
                aria-label={t("editor.media.moveUp")}
                disabled={attachedIndex === 0}
                onClick={() => move(attachedIndex, -1)}
              />
              <IconButton
                size="small"
                icon={RiArrowDownLine}
                aria-label={t("editor.media.moveDown")}
                disabled={attachedIndex === attached.length - 1}
                onClick={() => move(attachedIndex, 1)}
              />
            </>
          )}
          <IconButton
            size="small"
            icon={RiCloseLine}
            aria-label={t("editor.media.remove", { name: item.title || t("materials.untitled") })}
            onClick={() => setMedia(draft.media.filter((m) => m !== item))}
          />
        </div>
      </li>
    );
  }

  const tagHint =
    rules?.tag_syntax === "list"
      ? t("editor.tags.list")
      : rules?.tag_syntax === "hash_wrapped"
        ? t("editor.tags.hashWrapped")
        : t("editor.tags.hash");

  return (
    <div className="flex flex-col gap-4">
      {stale && dirty && (
        <div
          role="alert"
          className="flex flex-col gap-2 rounded-xl bg-status-yellow-background px-3 py-2.5 text-status-yellow-text"
        >
          <p className="flex items-start gap-2 text-body-2-medium">
            <RiErrorWarningLine className="mt-px size-4 shrink-0" aria-hidden />
            {t("editor.conflict.body", { version: variant.version })}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button size="small" leadingIcon={RiGitMergeLine} onClick={onMerge}>
              {t("editor.conflict.merge")}
            </Button>
            <Button size="small" variant="secondary" leadingIcon={RiRefreshLine} onClick={onDiscard}>
              {t("editor.conflict.discard")}
            </Button>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button variant="secondary" size="small" leadingIcon={RiFileCopyLine} onClick={onCopyMaster}>
          {t("editor.copyMaster")}
        </Button>
        <Dropdown isOpen={menuOpen} onOpenChange={setMenuOpen}>
          <DropdownTrigger
            aria-label={t("editor.variantMenu")}
            className="inline-flex size-8 shrink-0 items-center justify-center rounded-2lg border border-border-button-default bg-background-primary-default text-foreground-icon-primary shadow-xs hover:bg-background-primary-hover"
          >
            <RiMore2Fill className="size-4" aria-hidden />
          </DropdownTrigger>
          <DropdownPopover aria-label={t("editor.variantMenu")} placement="bottom end">
            <DropdownItem
              className="text-text-destructive"
              onSelect={() => {
                setMenuOpen(false);
                onRemove();
              }}
            >
              <RiDeleteBinLine className="size-5" aria-hidden />
              {t("editor.removePlatform")}
            </DropdownItem>
          </DropdownPopover>
        </Dropdown>
      </div>

      {usesTitle && (
        <div className="flex flex-col gap-1.5">
          <Input
            ref={register("title")}
            label={t("fields.title")}
            value={draft.title}
            onChange={(title) => onChange((d) => ({ ...d, title }))}
            isInvalid={blocks("title")}
            isRequired={rules?.title_required}
          />
          {rules?.title_max != null && (
            <CountBar count={plainLength(draft.title.trim())} max={rules.title_max} label={t("editor.count.title")} />
          )}
        </div>
      )}

      <div className="flex flex-col gap-1.5">
        <Textarea
          ref={register("body")}
          label={rules?.thread && draft.thread.length ? t("editor.thread.first") : t("fields.body")}
          value={draft.body}
          onChange={(body) => onChange((d) => ({ ...d, body }))}
          rows={8}
          autoResize
          maxRows={24}
          isInvalid={blocks("body")}
          hint={rules?.body_format === "markdown" ? t("editor.markdownHint") : undefined}
        />
        <CountBar
          count={bodyCount}
          max={rules?.body_max ?? null}
          recommended={rules?.body_recommended ?? null}
          label={t("editor.count.body")}
        />
        {rules?.body_counter === "x_weighted" && (
          <p className="text-caption-1-regular text-text-tertiary">{t("editor.count.xWeighted")}</p>
        )}
      </div>

      {rules?.thread && (
        <section aria-label={t("editor.thread.title")} className="flex flex-col gap-3">
          {draft.thread.map((item, i) => (
            <div key={i} className="flex flex-col gap-1.5">
              <div className="flex items-end gap-2">
                <Textarea
                  ref={register(`thread-${i}`)}
                  label={t("editor.thread.item", { n: i + 2 })}
                  value={item}
                  onChange={(value) =>
                    onChange((d) => ({ ...d, thread: d.thread.map((old, j) => (j === i ? value : old)) }))
                  }
                  rows={3}
                  autoResize
                  maxRows={12}
                  isInvalid={blocks("thread", i)}
                  className="flex-1"
                />
                <IconButton
                  size="small"
                  icon={RiCloseLine}
                  aria-label={t("editor.thread.remove", { n: i + 2 })}
                  onClick={() => onChange((d) => ({ ...d, thread: d.thread.filter((_, j) => j !== i) }))}
                />
              </div>
              <CountBar
                count={countText(item, rules.body_counter)}
                max={rules.body_max}
                label={t("editor.thread.item", { n: i + 2 })}
              />
            </div>
          ))}
          <Button
            variant="secondary"
            size="small"
            leadingIcon={RiAddLine}
            className="self-start"
            onClick={() => onChange((d) => ({ ...d, thread: [...d.thread, ""] }))}
          >
            {t("editor.thread.add")}
          </Button>
        </section>
      )}

      <div className="flex flex-col gap-1">
        <Input
          ref={register("tags")}
          label={t("fields.tags")}
          value={draft.tags}
          onChange={(tags) => onChange((d) => ({ ...d, tags }))}
          placeholder={t("materials.tagsPlaceholder")}
          isInvalid={blocks("tags")}
          hint={rules?.tag_max ? `${tagHint} ${t("editor.tags.max", { max: rules.tag_max })}` : tagHint}
        />
      </div>

      <section
        ref={register("media")}
        tabIndex={-1}
        aria-label={t("editor.media.title")}
        className="flex flex-col gap-2 rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-body-medium text-text-primary">{t("editor.media.title")}</span>
          <span className="text-caption-1-regular text-text-tertiary">
            {rules ? mediaRuleText(rules, t) : ""}
          </span>
        </div>
        {/* A cover on a platform without covers still shows, with its warning, so it can be removed. */}
        {(usesCover || covers.length > 0) && (
          <div ref={register("cover")} tabIndex={-1} className="flex flex-col gap-2 outline-none">
            <span className="flex items-center gap-2 text-caption-1-medium text-text-secondary">
              {t("editor.media.cover")}
              {rules?.cover === "required" && (
                <Chip variant="caption" color="soft">
                  {t("editor.media.required")}
                </Chip>
              )}
              {rules?.cover_ratio_hint.length ? (
                <span className="text-text-tertiary tabular-nums">{rules.cover_ratio_hint.join(" / ")}</span>
              ) : null}
            </span>
            {covers.length ? (
              <ul className="flex flex-col gap-2">{covers.map((item) => renderMedia(item, null))}</ul>
            ) : !usesCover ? null : (
              <Button
                variant="secondary"
                size="small"
                leadingIcon={RiImageAddLine}
                className="self-start"
                onClick={() => setPicking("cover")}
              >
                {t("editor.media.chooseCover")}
              </Button>
            )}
          </div>
        )}
        {attached.length > 0 && (
          <ul className="flex flex-col gap-2">{attached.map((item, i) => renderMedia(item, i))}</ul>
        )}
        <Button
          variant="secondary"
          size="small"
          leadingIcon={RiImageAddLine}
          className="self-start"
          disabled={rules?.media_max != null && attached.length >= rules.media_max}
          onClick={() => setPicking("media")}
        >
          {t("editor.media.addFromLibrary")}
        </Button>
      </section>

      <FormError message={error} />
      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-separator-border pt-3">
        <span className="text-caption-1-regular text-text-tertiary">
          {dirty
            ? t("editor.unsaved")
            : variant.version === 0
              ? t("editor.notWritten")
              : t("editor.savedVersion", { version: variant.version })}
        </span>
        <span className="hidden items-center gap-1 text-caption-1-regular text-text-tertiary sm:inline-flex">
          <Kbd>{modKey()}</Kbd>
          <Kbd>S</Kbd>
        </span>
        <Button leadingIcon={RiSave3Line} disabled={!dirty || saving || stale} onClick={onSave}>
          {saving ? t("common.saving") : t("editor.saveVariant")}
        </Button>
      </div>

      {picking && (
        <MediaPicker
          title={picking === "cover" ? t("editor.media.chooseCover") : t("editor.media.addFromLibrary")}
          hint={picking === "cover" ? t("editor.media.pickCoverHint") : t("editor.media.pickHint")}
          kinds={picking === "cover" ? ["image"] : kinds}
          single={picking === "cover"}
          exclude={new Set(draft.media.map((m) => m.material_id))}
          onClose={() => setPicking(null)}
          onPick={(materials) => {
            const added = materials.map((m) =>
              toDraftMedia(m, picking === "cover" ? "cover" : m.kind === "video" ? "video" : "inline"),
            );
            setMedia(picking === "cover" ? [...added, ...attached] : [...draft.media, ...added]);
            setPicking(null);
          }}
        />
      )}
    </div>
  );
}

type Translate = ReturnType<typeof useI18n>["t"];

/** ⌘ on Apple keyboards, Ctrl elsewhere; the shortcut listens for both. */
function modKey(): string {
  return /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";
}

/** "1–9 images, best at 3:4", from the registry's rules. */
function mediaRuleText(rules: ContentRules, t: Translate): string {
  const kinds = rules.media_kinds.map((kind) => t(`materials.kind.${kind}`)).join(t("common.orSeparator"));
  if (rules.media_min === 0 && rules.media_max === null) return t("editor.media.optional");
  const count =
    rules.media_max === null
      ? t("editor.media.atLeast", { min: rules.media_min })
      : rules.media_min === rules.media_max
        ? t("editor.media.exactly", { count: rules.media_max })
        : rules.media_min === 0
          ? t("editor.media.atMost", { max: rules.media_max })
          : t("editor.media.range", { min: rules.media_min, max: rules.media_max });
  const ratio = rules.media_ratio_hint.length ? t("editor.media.bestAt", { ratios: rules.media_ratio_hint.join(" / ") }) : "";
  return [`${kinds} ${count}`, ratio].filter(Boolean).join(t("common.listSeparator"));
}
