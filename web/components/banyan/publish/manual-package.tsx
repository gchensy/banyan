"use client";

import { RiCheckboxCircleLine, RiDownload2Line, RiExternalLinkLine, RiFilmLine } from "@remixicon/react";
import { useCallback, useState, type FormEvent, type ReactNode } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { materialFileUrl } from "@/lib/api";
import { fromLocalInput } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import type { Target } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { CopyButton } from "./copy-button";

/** The manual channel's publish package: the payload frozen at prefill (docs/05 §5.1, docs/09 §2). */
export interface PublishPackage {
  title: string;
  body: string;
  tags: string[];
  thread: string[];
  media: { material_id: string; role: string; kind: string; width: number | null; height: number | null }[];
  publish_url: string;
}

const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : []);

export function packageOf(payload: Target["payload"]): PublishPackage | null {
  if (!payload) return null;
  const media = Array.isArray(payload.media) ? payload.media : [];
  return {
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

/**
 * The guided steps for a manual target: copy, open the publish page, paste, publish there, then
 * paste the post's link back here (docs/05 §5.1). Banyan never publishes it itself.
 */
export function ManualPackage({
  target,
  pkg,
  busy,
  error,
  onDone,
}: {
  target: Target;
  pkg: PublishPackage;
  busy: boolean;
  error: string | null;
  onDone: (postUrl: string, publishedAt: string | null) => void;
}) {
  const { t } = useI18n();
  const { steps, mark } = useCopiedSteps(target.id);
  const [url, setUrl] = useState("");
  const [when, setWhen] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!url.trim()) return;
    onDone(url.trim(), fromLocalInput(when));
  }

  return (
    <div className="flex flex-col gap-4">
      <ol className="flex flex-col gap-3">
        {pkg.title && (
          <Step label={t("publish.manual.title")} text={pkg.title}>
            <CopyButton text={pkg.title} label={t("publish.copy.title")} done={steps.has("title")} onCopied={() => mark("title")} />
          </Step>
        )}
        <Step label={t("publish.manual.body")} text={pkg.body} long>
          <CopyButton text={pkg.body} label={t("publish.copy.body")} done={steps.has("body")} onCopied={() => mark("body")} />
        </Step>
        {pkg.tags.length > 0 && (
          <Step label={t("publish.manual.tags")} text={pkg.tags.join(" ")}>
            <CopyButton
              text={pkg.tags.join(" ")}
              label={t("publish.copy.tags")}
              done={steps.has("tags")}
              onCopied={() => mark("tags")}
            />
          </Step>
        )}
        {pkg.thread.map((item, i) => (
          <Step key={i} label={t("editor.thread.item", { n: i + 2 })} text={item} long>
            <CopyButton
              text={item}
              label={t("publish.copy.post", { n: i + 2 })}
              done={steps.has(`thread-${i}`)}
              onCopied={() => mark(`thread-${i}`)}
            />
          </Step>
        ))}
        {pkg.media.length > 0 && (
          <li className="flex flex-col gap-2">
            <span className="text-caption-1-medium text-text-secondary">{t("publish.manual.media", { count: pkg.media.length })}</span>
            <ul className="flex flex-wrap gap-2">
              {pkg.media.map((m, i) => (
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

      <form onSubmit={submit} className="flex flex-col gap-3 rounded-xl border border-border-button-default p-3">
        <span className="flex items-center gap-2 text-body-medium text-text-primary">
          {t("publish.manual.doneTitle")}
          <Chip variant="caption" color="soft">
            {t("publish.manual.humanOnly")}
          </Chip>
        </span>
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
