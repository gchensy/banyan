"use client";

import {
  RiCheckLine,
  RiCloseLine,
  RiErrorWarningLine,
  RiFileCopyLine,
  RiLoader4Line,
  RiRefreshLine,
  RiUploadCloud2Line,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { ApiError, apiUpload, errorMessage, type Schemas } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, LICENSES, type License, type Material } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { Panel } from "../page";
import { SelectField } from "../ui/select-field";
import { licenseLabel } from "./kinds";

type UploadState = "queued" | "uploading" | "created" | "duplicate" | "failed";

interface UploadItem {
  key: string;
  file: File;
  /** Captured when the file was added, so changing the defaults later doesn't touch queued files. */
  tags: string;
  license: License;
  state: UploadState;
  progress: number;
  error?: string;
  /** Network trouble or a server error; a refused file (415, 413, 422) fails the same way again. */
  retryable?: boolean;
  material?: Material;
}

let serial = 0;

/**
 * The backend's default `BANYAN_MAX_UPLOAD_MB`. No endpoint exposes the configured value yet, so the
 * default is checked here: the server refuses an oversized body before reading it, which the browser
 * usually reports as a dropped connection (a "network error"), not the 413 FILE_TOO_LARGE it means.
 * A server configured with a different limit still answers for itself on files under this one.
 */
const MAX_UPLOAD_MB = 200;
const MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024;

/**
 * The upload queue: files go up one at a time, which keeps SQLite's single writer free for the rest
 * of the app and makes the progress readable. A 200 with `deduplicated: true` is not an error: the
 * same bytes are already in the library, and the existing material is what comes back (docs/07 §3).
 */
export function useUploads() {
  const { t } = useI18n();
  const client = useQueryClient();
  const [items, setItems] = useState<UploadItem[]>([]);
  const [tick, setTick] = useState(0);
  const running = useRef(false);

  const update = useCallback((key: string, patch: Partial<UploadItem>) => {
    setItems((all) => all.map((item) => (item.key === key ? { ...item, ...patch } : item)));
  }, []);

  useEffect(() => {
    if (running.current) return;
    const next = items.find((item) => item.state === "queued");
    if (!next) return;
    running.current = true;
    update(next.key, { state: "uploading", progress: 0, error: undefined });
    const form = new FormData();
    form.append("file", next.file);
    if (next.tags.trim()) form.append("tags", next.tags);
    form.append("license", next.license);
    apiUpload<Schemas["MaterialUploadOut"]>("/materials", form, {
      onProgress: (progress) => update(next.key, { progress }),
    })
      .then(({ data }) => {
        update(next.key, {
          state: data.deduplicated ? "duplicate" : "created",
          progress: 1,
          material: data.material,
        });
        void client.invalidateQueries({ queryKey: keys.materialsAll });
      })
      .catch((error: unknown) =>
        update(next.key, {
          state: "failed",
          error: errorMessage(error, t),
          retryable: !(error instanceof ApiError) || error.status === 0 || error.status >= 500,
        }),
      )
      .finally(() => {
        running.current = false;
        setTick((n) => n + 1); // Look for the next queued file.
      });
  }, [items, tick, update, client, t]);

  const add = useCallback(
    (files: Iterable<File>, defaults: { tags: string; license: License }) => {
      const added = [...files].map<UploadItem>((file) => {
        const base = { key: `upload-${++serial}`, file, ...defaults, progress: 0 };
        return file.size > MAX_UPLOAD_BYTES
          ? { ...base, state: "failed", error: t("errors.FILE_TOO_LARGE", { max_mb: MAX_UPLOAD_MB }), retryable: false }
          : { ...base, state: "queued" };
      });
      if (added.length) setItems((all) => [...all, ...added]);
    },
    [t],
  );

  return {
    items,
    add,
    retry: (key: string) => update(key, { state: "queued", progress: 0, error: undefined }),
    remove: (key: string) => setItems((all) => all.filter((item) => item.key !== key || item.state === "uploading")),
    clearFinished: () => setItems((all) => all.filter((item) => item.state === "queued" || item.state === "uploading")),
  };
}

export type Uploads = ReturnType<typeof useUploads>;

/** Drop zone, the defaults applied to new uploads, and the queue. */
export function UploadPanel({
  uploads,
  inputRef,
  onOpen,
}: {
  uploads: Uploads;
  inputRef: React.RefObject<HTMLInputElement | null>;
  onOpen: (material: Material) => void;
}) {
  const { t } = useI18n();
  const [dragging, setDragging] = useState(false);
  const [tags, setTags] = useState("");
  const [license, setLicense] = useState<License>("unknown");
  const defaults = { tags, license };

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    uploads.add(event.dataTransfer.files, defaults);
  }

  const finished = uploads.items.some((item) => item.state !== "queued" && item.state !== "uploading");
  return (
    <Panel>
      <input
        ref={inputRef}
        type="file"
        multiple
        hidden
        onChange={(event) => {
          if (event.target.files) uploads.add(event.target.files, defaults);
          event.target.value = ""; // Choosing the same file again still fires change.
        }}
      />
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,320px)]">
        <div
          onDragOver={(event) => {
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={cx(
            "flex min-h-[132px] flex-col items-center justify-center gap-2 rounded-xl border-[1.5px] border-dashed px-4 py-5 text-center transition-colors duration-150",
            dragging
              ? "border-border-focus-ring bg-background-primary-hover"
              : "border-border-button-hover bg-background-primary-default dark:bg-background-tertiary-default",
          )}
        >
          <span className="flex size-10 items-center justify-center rounded-full bg-file-upload-icon-background text-file-upload-icon-foreground">
            <RiUploadCloud2Line className="size-5" aria-hidden />
          </span>
          <p className="text-body-medium text-text-primary">
            {t("materials.upload.drop")}{" "}
            <button
              type="button"
              onClick={() => inputRef.current?.click()}
              className="rounded text-text-primary underline underline-offset-2 outline-none hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
            >
              {t("materials.upload.choose")}
            </button>
          </p>
          <p className="max-w-[460px] text-caption-1-regular text-text-tertiary">{t("materials.upload.hint")}</p>
        </div>
        <div className="flex flex-col gap-3">
          <p className="text-caption-1-medium text-text-tertiary">{t("materials.upload.defaults")}</p>
          <Input
            label={t("fields.tags")}
            placeholder={t("materials.tagsPlaceholder")}
            value={tags}
            onChange={setTags}
            size="small"
          />
          <SelectField
            label={t("fields.license")}
            value={license}
            onChange={(value) => setLicense(value as License)}
            options={LICENSES.map((id) => ({ id, label: t(licenseLabel(id)) }))}
            size="sm"
          />
        </div>
      </div>
      {uploads.items.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2 px-1">
            <span className="text-caption-1-medium text-text-tertiary">
              {t("materials.upload.queue", { count: uploads.items.length })}
            </span>
            {finished && (
              <Button variant="ghost" size="xs" onClick={uploads.clearFinished}>
                {t("materials.upload.clear")}
              </Button>
            )}
          </div>
          <ul className="flex flex-col gap-1.5">
            {uploads.items.map((item) => (
              <UploadRow key={item.key} item={item} uploads={uploads} onOpen={onOpen} />
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function UploadRow({ item, uploads, onOpen }: { item: UploadItem; uploads: Uploads; onOpen: (m: Material) => void }) {
  const { t } = useI18n();
  const percent = Math.round(item.progress * 100);
  const status = {
    queued: { icon: RiLoader4Line, tone: "text-foreground-icon-tertiary", text: t("materials.upload.queued") },
    uploading: { icon: RiLoader4Line, tone: "text-foreground-icon-secondary animate-spin", text: `${percent}%` },
    created: { icon: RiCheckLine, tone: "text-status-lime-text", text: t("materials.upload.created") },
    duplicate: { icon: RiFileCopyLine, tone: "text-status-blue-text", text: t("materials.upload.duplicate") },
    failed: { icon: RiErrorWarningLine, tone: "text-text-error-primary", text: item.error ?? "" },
  }[item.state];
  const Icon = status.icon;
  return (
    <li className="relative flex items-center gap-3 overflow-hidden rounded-xl bg-background-primary-default px-3 py-2 shadow-xs dark:bg-background-tertiary-default">
      {item.state === "uploading" && (
        <span
          aria-hidden
          className="absolute inset-y-0 start-0 bg-background-secondary-hover transition-[width] duration-200"
          style={{ width: `${percent}%` }}
        />
      )}
      <Icon className={cx("relative size-4 shrink-0", status.tone)} aria-hidden />
      <span className="relative flex min-w-0 flex-1 flex-col">
        <span className="truncate text-body-2-medium text-text-primary">{item.file.name}</span>
        <span
          className={cx(
            "text-caption-1-regular",
            item.state === "failed" ? "text-text-error-primary" : "truncate text-text-tertiary",
          )}
          role={item.state === "failed" ? "alert" : undefined}
        >
          {formatBytes(item.file.size)} · {status.text}
        </span>
      </span>
      <span className="relative flex shrink-0 items-center gap-1">
        {item.material && (
          <Button variant="secondary" size="xs" onClick={() => item.material && onOpen(item.material)}>
            {t("materials.upload.view")}
          </Button>
        )}
        {item.state === "failed" && item.retryable && (
          <Button variant="secondary" size="xs" leadingIcon={RiRefreshLine} onClick={() => uploads.retry(item.key)}>
            {t("common.retry")}
          </Button>
        )}
        {item.state !== "uploading" && (
          <Button
            variant="ghost"
            size="xs"
            iconOnly
            leadingIcon={RiCloseLine}
            aria-label={t("materials.upload.remove", { name: item.file.name })}
            onClick={() => uploads.remove(item.key)}
          />
        )}
      </span>
    </li>
  );
}
