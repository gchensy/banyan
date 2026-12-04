/**
 * Pure types shared by all DOM fillers.
 * Names match backend/banyan/platforms/registry.py and docs/02 §4 verbatim.
 */

export type ContentType = "dynamic" | "article" | "video";

export type ExtensionField = "title" | "body" | "tags" | "media" | "cover";

export interface PayloadMediaItem {
  material_id: string;
  role: "cover" | "inline" | "video" | string;
  position: number;
  kind: "image" | "video" | string;
  mime: string | null;
  sha256: string | null;
  width: number | null;
  height: number | null;
}

export interface TaskPayload {
  platform: string;
  content_type: ContentType | string;
  title: string | null;
  body: string;
  tags: string[];
  thread?: string[];
  extra?: Record<string, unknown>;
  media: PayloadMediaItem[];
  publish_url: string;
  fields: ExtensionField[];
  scheduled?: boolean;
  scheduled_at?: string | null;
  trigger?: string | null;
}

export interface FillFile {
  file: File;
  role: "cover" | "inline" | "video" | string;
  kind: "image" | "video" | string;
  position: number;
}

export type FillFileInput = File | FillFile;

export interface FillOptions {
  /** Max time (ms) to wait for an editor/input to mount. Default: 8000. */
  waitTimeoutMs?: number;
  /** Polling interval (ms) while waiting for elements. Default: 150. */
  pollIntervalMs?: number;
  /** Delay (ms) between sequential actions like tag entry. Default: 120. */
  stepDelayMs?: number;
  /** Max time (ms) to wait for a follow-up form after media upload (e.g. Bilibili video). Default: 15000. */
  postUploadTimeoutMs?: number;
}

export interface FillResult {
  filled: ExtensionField[];
  unfilled: ExtensionField[];
  notes?: string[];
}

export type FillerFn = (
  doc: Document,
  payload: TaskPayload,
  fields: readonly ExtensionField[],
  files: readonly FillFileInput[],
  options?: FillOptions,
) => Promise<FillResult>;

export function normalizeFiles(files: readonly FillFileInput[]): FillFile[] {
  return files.map((item, idx) => {
    if ("file" in item && item.file instanceof File) {
      return item;
    }
    const f = item as File;
    const isVideo = f.type.startsWith("video/");
    return {
      file: f,
      role: isVideo ? "video" : "inline",
      kind: isVideo ? "video" : "image",
      position: idx,
    };
  });
}

export function resolveOptions(options?: FillOptions): Required<FillOptions> {
  return {
    waitTimeoutMs: options?.waitTimeoutMs ?? 8000,
    pollIntervalMs: options?.pollIntervalMs ?? 150,
    stepDelayMs: options?.stepDelayMs ?? 120,
    postUploadTimeoutMs: options?.postUploadTimeoutMs ?? 15000,
  };
}
