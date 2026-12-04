"use client";

import {
  RiCheckboxCircleLine,
  RiDownload2Line,
  RiExternalLinkLine,
  RiFilmLine,
  RiPuzzleLine,
} from "@remixicon/react";
import { useCallback, useState, type FormEvent, type ReactNode } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { materialFileUrl } from "@/lib/api";
import { fromLocalInput } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { unfilledFieldsOf } from "@/lib/publish";
import type { Platform, Target } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { CopyButton } from "./copy-button";

/** The publish package: the payload frozen at prefill (docs/05 §5.1–§5.2, docs/09 §2). */
export interface PublishPackage {
  content_type: string;
  title: string;
  body: string;
  tags: string[];
  thread: string[];
  media: { material_id: string; role: string; kind: string; width: number | null; height: number | null }[];
  publish_url: string;
}

const KNOWN_FIELDS = new Set(["title", "body", "tags", "media", "cover", "thread"]);

const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];

export function packageOf(payload: Target["payload"]): PublishPackage | null {
  if (!payload) return null;
  const media = Array.isArray(payload.media) ? payload.media : [];
  return {
    content_type: typeof payload.content_type === "string" ? payload.content_type : "",
    title: typeof payload.title === "string" ? payload.title : "",
    body: typeof payload.body === "string" ? payload.body : "",
    tags: strings(payload.tags),
    thread: strings(payload.thread),
    media: media
      .filter((m): m is Record<string, unknown> => Boolean(m) && typeof m === "object")
      .map((m) => ({
        material_id: String(m.material_id ?? ""),
        role: String(m.role ?? "inline"),
        kind: String(m.kind ?? "image"),
        width: typeof m.width === "number" ? m.width : null,
        height: typeof m.height === "number" ? m.height : null,
      })),
    publish_url: typeof payload.publish_url === "string" ? payload.publish_url : "",
  };
}

const copiedKey = (targetId: string) => `banyan:copied:${targetId}`;

/** Forget a target's copy progress once it is published or cancelled. */
export function forgetCopiedSteps(targetId: string) {
  try {
    window.localStorage.removeItem(copiedKey(targetId));
  } catch {
    // Storage can be blocked; nothing was kept then either.
  }
}

/**
 * Which steps were copied, kept per target in this browser, so coming back shows how far the person
 * got (docs/10 §7).
 */
function useCopiedSteps(targetId: string) {
  const storageKey = copiedKey(targetId);
  const [steps, setSteps] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(window.localStorage.getItem(storageKey) ?? "[]") as string[]);
    } catch {
      return new Set();
    }
  });
  const mark = useCallback(
    (step: string) =>
      setSteps((previous) => {
        const next = new Set(previous).add(step);
        try {
          window.localStorage.setItem(storageKey, JSON.stringify([...next]));
        } catch {
          // Still marked for this visit.
        }
        return next;
      }),
    [storageKey],
  );
  return { steps, mark };
}

interface MediaItem {
  item: PublishPackage["media"][number];
  index: number;
}

/**
 * Guided steps for an `awaiting_manual` target:
 * - Manual channel: full copy package, open publish page, then paste post link back (docs/05 §5.1).
 * - Browser extension channel: prominent "filled in browser, check that tab" prompt with `filled_url`,
 *   copy guidance focused on unfilled fields (plus collapsible backup copy for already-filled fields),
 *   and manual URL backfill in case automatic link capture doesn't trigger (docs/05 §5.2).
 */
export function ManualPackage({
  target,
  pkg,
  platform,
  busy,
  error,
  onDone,
}: {
  target: Target;
  pkg: PublishPackage;
  platform?: Platform;
  busy: boolean;
  error: string | null;
  onDone: (postUrl: string, publishedAt: string | null) => void;
}) {
  const { t } = useI18n();
  const { steps, mark } = useCopiedSteps(target.id);
  const [url, setUrl] = useState("");
  const [when, setWhen] = useState("");

  const isExtension = target.channel?.kind === "extension";
  const extensionFills = new Set<string>(
    isExtension && platform && pkg.content_type ? (platform.content_types[pkg.content_type]?.extension_fills ?? []) : [],
  );
  const reportedUnfilled = new Set<string>(isExtension ? unfilledFieldsOf(target) : []);

  const mediaIndexed: MediaItem[] = pkg.media.map((item, index) => ({ item, index }));
  const coverMedia = mediaIndexed.filter((m) => m.item.role === "cover");
  const mainMedia = mediaIndexed.filter((m) => m.item.role !== "cover");

  const titlePresent = Boolean(pkg.title);
  const bodyPresent = Boolean(pkg.body);
  const tagsPresent = pkg.tags.length > 0;
  const threadPresent = pkg.thread.length > 0;
  const mainMediaPresent = mainMedia.length > 0;
  const coverMediaPresent = coverMedia.length > 0;

  // For extension targets, split present fields into what still needs manual copying vs what was prefilled.
  const titleUnfilled = !isExtension || !extensionFills.has("title") || reportedUnfilled.has("title");
  const bodyUnfilled = !isExtension || !extensionFills.has("body") || reportedUnfilled.has("body");
  const tagsUnfilled = !isExtension || !extensionFills.has("tags") || reportedUnfilled.has("tags");
  const threadUnfilled = true; // The extension never fills X threads (docs/05 §5.2).
  const mainMediaUnfilled = !isExtension || !extensionFills.has("media") || reportedUnfilled.has("media");
  const coverMediaUnfilled = !isExtension || !extensionFills.has("cover") || reportedUnfilled.has("cover");

  const renderedUnfilledKeys = new Set<string>();
  if (titlePresent && titleUnfilled) renderedUnfilledKeys.add("title");
  if (bodyPresent && bodyUnfilled) renderedUnfilledKeys.add("body");
  if (tagsPresent && tagsUnfilled) renderedUnfilledKeys.add("tags");
  if (threadPresent && threadUnfilled) renderedUnfilledKeys.add("thread");
  if (mainMediaPresent && mainMediaUnfilled) renderedUnfilledKeys.add("media");
  if (coverMediaPresent && coverMediaUnfilled) renderedUnfilledKeys.add("cover");
  const extraUnfilled = [...reportedUnfilled].filter((field) => !renderedUnfilledKeys.has(field));

  const hasPrefilledFields =
    isExtension &&
    ((titlePresent && !titleUnfilled) ||
      (bodyPresent && !bodyUnfilled) ||
      (tagsPresent && !tagsUnfilled) ||
      (mainMediaPresent && !mainMediaUnfilled) ||
      (coverMediaPresent && !coverMediaUnfilled));

  const hasUnfilledFields =
    (titlePresent && titleUnfilled) ||
    (bodyPresent && bodyUnfilled) ||
    (tagsPresent && tagsUnfilled) ||
    (threadPresent && threadUnfilled) ||
    (mainMediaPresent && mainMediaUnfilled) ||
    (coverMediaPresent && coverMediaUnfilled) ||
    extraUnfilled.length > 0;

  function renderSteps(onlyUnfilled: boolean) {
    const showTitle = titlePresent && (onlyUnfilled ? titleUnfilled : !titleUnfilled);
    const showBody = bodyPresent && (onlyUnfilled ? bodyUnfilled : !bodyUnfilled);
    const showTags = tagsPresent && (onlyUnfilled ? tagsUnfilled : !tagsUnfilled);
    const showThread = threadPresent && (onlyUnfilled ? threadUnfilled : !threadUnfilled);
    const shownMedia = [
      ...(mainMediaPresent && (onlyUnfilled ? mainMediaUnfilled : !mainMediaUnfilled) ? mainMedia : []),
      ...(coverMediaPresent && (onlyUnfilled ? coverMediaUnfilled : !coverMediaUnfilled) ? coverMedia : []),
    ].sort((a, b) => a.index - b.index);

    return (
      <ol className="flex flex-col gap-3">
        {showTitle && (
          <Step label={t("publish.manual.title")} text={pkg.title}>
            <CopyButton text={pkg.title} label={t("publish.copy.title")} done={steps.has("title")} onCopied={() => mark("title")} />
          </Step>
        )}
        {showBody && (
          <Step label={t("publish.manual.body")} text={pkg.body} long>
            <CopyButton text={pkg.body} label={t("publish.copy.body")} done={steps.has("body")} onCopied={() => mark("body")} />
          </Step>
        )}
        {showTags && (
          <Step label={t("publish.manual.tags")} text={pkg.tags.join(" ")}>
            <CopyButton
              text={pkg.tags.join(" ")}
              label={t("publish.copy.tags")}
              done={steps.has("tags")}
              onCopied={() => mark("tags")}
            />
          </Step>
        )}
        {showThread &&
          pkg.thread.map((item, i) => (
            <Step key={i} label={t("editor.thread.item", { n: i + 2 })} text={item} long>
              <CopyButton
                text={item}
                label={t("publish.copy.post", { n: i + 2 })}
                done={steps.has(`thread-${i}`)}
                onCopied={() => mark(`thread-${i}`)}
              />
            </Step>
          ))}
        {shownMedia.length > 0 && (
          <li className="flex flex-col gap-2">
            <span className="text-caption-1-medium text-text-secondary">
              {t("publish.manual.media", { count: shownMedia.length })}
            </span>
            <ul className="flex flex-wrap gap-2">
              {shownMedia.map(({ item: m, index: i }) => (
                <li key={`${m.material_id}-${i}`}>
                  <a
                    href={materialFileUrl(m.material_id)}
                    download
                    onClick={() => mark(`media-${i}`)}
                    className="group flex w-24 flex-col overflow-hidden rounded-lg border border-border-button-default bg-background-primary-default text-caption-1-medium text-text-secondary outline-none hover:border-border-button-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring dark:bg-background-tertiary-default"
                  >
                    <span className="relative flex aspect-square items-center justify-center bg-background-tertiary-default">
                      {m.kind === "image" ? (
                        <img src={materialFileUrl(m.material_id, "thumb")} alt="" className="size-full object-cover" />
                      ) : (
                        <RiFilmLine className="size-6 text-foreground-icon-tertiary" aria-hidden />
                      )}
                      {m.role === "cover" && (
                        <span className="absolute inset-x-0 bottom-0 bg-black/50 py-px text-center text-caption-2-medium text-text-white">
                          {t("editor.media.cover")}
                        </span>
                      )}
                    </span>
                    <span className="flex items-center justify-center gap-1 py-1">
                      {steps.has(`media-${i}`) ? (
                        <RiCheckboxCircleLine className="size-3.5 text-status-lime-text" aria-hidden />
                      ) : (
                        <RiDownload2Line className="size-3.5" aria-hidden />
                      )}
                      {t("publish.manual.download", { n: i + 1 })}
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          </li>
        )}
      </ol>
    );
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!url.trim()) return;
    onDone(url.trim(), fromLocalInput(when));
  }

  const tabLink = target.filled_url || pkg.publish_url;

  return (
    <div className="flex flex-col gap-4">
      {isExtension ? (
        <>
          <div
            className={
              hasPrefilledFields
                ? "flex flex-col gap-2 rounded-xl bg-status-lime-background p-3.5 text-status-lime-text"
                : "flex flex-col gap-2 rounded-xl bg-status-blue-background p-3.5 text-status-blue-text"
            }
          >
            <p className="flex items-start gap-2 text-body-medium">
              {hasPrefilledFields ? (
                <RiCheckboxCircleLine className="mt-0.5 size-5 shrink-0" aria-hidden />
              ) : (
                <RiPuzzleLine className="mt-0.5 size-5 shrink-0" aria-hidden />
              )}
              <span>
                {t(hasPrefilledFields ? "publish.extensionFilled.title" : "publish.extensionFilled.openOnlyTitle")}
              </span>
            </p>
            <p className="text-body-2-regular">{t("publish.extensionFilled.tabHint")}</p>
            {tabLink && (
              <a
                href={tabLink}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex max-w-full items-center gap-1.5 self-start rounded-lg bg-background-primary-default px-3 py-1.5 text-body-2-medium text-text-primary shadow-xs outline-none hover:bg-background-primary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring dark:bg-background-secondary-default"
              >
                <RiExternalLinkLine className="size-4 shrink-0" aria-hidden />
                <span className="shrink-0">{t("publish.extensionFilled.openTab")}</span>
                <span className="truncate font-mono text-caption-1-regular text-text-tertiary" dir="ltr">
                  {tabLink}
                </span>
              </a>
            )}
          </div>

          {hasUnfilledFields && (
            <div className="flex flex-col gap-3 rounded-xl border border-border-button-default bg-background-primary-default p-3.5 dark:bg-background-tertiary-default">
              <div className="flex flex-col gap-0.5">
                <span className="text-body-medium text-text-primary">{t("publish.extensionFilled.unfilledTitle")}</span>
                <span className="text-caption-1-regular text-text-secondary">
                  {t("publish.extensionFilled.unfilledHint")}
                </span>
              </div>
              {renderSteps(true)}
              {extraUnfilled.length > 0 && (
                <p className="text-caption-1-regular text-text-secondary">
                  {t("publish.extensionFilled.unfilledOther", {
                    fields: extraUnfilled
                      .map((f) =>
                        KNOWN_FIELDS.has(f) ? t(`publish.extensionFilled.field.${f}` as MessageKey) : f,
                      )
                      .join(t("common.listSeparator")),
                  })}
                </p>
              )}
            </div>
          )}

          {hasPrefilledFields && (
            <details className="rounded-xl border border-border-button-default px-3.5 py-2.5">
              <summary className="cursor-pointer text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring">
                {t("publish.extensionFilled.backupToggle")}
              </summary>
              <div className="mt-3">{renderSteps(false)}</div>
            </details>
          )}
        </>
      ) : (
        <>
          {renderSteps(true)}
          {pkg.publish_url && (
            <a
              href={pkg.publish_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 self-start rounded-lg bg-button-primary px-3 py-1.5 text-body-medium text-text-white shadow-xs outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring focus-visible:ring-offset-2"
            >
              <RiExternalLinkLine className="size-4" aria-hidden />
              {t("publish.manual.open")}
            </a>
          )}
        </>
      )}

      <form onSubmit={submit} className="flex flex-col gap-3 rounded-xl border border-border-button-default p-3">
        <div className="flex flex-col gap-1">
          <span className="flex flex-wrap items-center gap-2 text-body-medium text-text-primary">
            {t("publish.manual.doneTitle")}
            <Chip variant="caption" color="soft">
              {t("publish.manual.humanOnly")}
            </Chip>
          </span>
          {isExtension && (
            <p className="text-caption-1-regular text-text-secondary">{t("publish.extensionFilled.backfillHint")}</p>
          )}
        </div>
        <Input
          label={t("publish.manual.postUrl")}
          type="url"
          inputMode="url"
          placeholder="https://"
          value={url}
          onChange={setUrl}
          isRequired
        />
        <Input
          label={t("publish.manual.publishedAt")}
          type="datetime-local"
          value={when}
          onChange={setWhen}
          hint={t("publish.manual.publishedAtHint")}
        />
        <FormError message={error} />
        <Button type="submit" leadingIcon={RiCheckboxCircleLine} disabled={busy || !url.trim()} className="self-start">
          {t("publish.manual.markDone")}
        </Button>
      </form>
    </div>
  );
}

function Step({ label, text, long = false, children }: { label: string; text: string; long?: boolean; children: ReactNode }) {
  return (
    <li className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-caption-1-medium text-text-secondary">{label}</span>
        {children}
      </div>
      <p
        className={
          long
            ? "max-h-40 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-background-tertiary-default px-3 py-2 text-body-2-regular text-text-primary"
            : "truncate rounded-lg bg-background-tertiary-default px-3 py-2 text-body-2-regular text-text-primary"
        }
      >
        {text}
      </p>
    </li>
  );
}
