/**
 * Chunked media transfer between MV3 service worker and content script.
 *
 * Why chunked streaming over a chrome.runtime.Port:
 *   1. Chromium limits single extension IPC messages (`sendMessage` / `Port.postMessage`)
 *      to 64 MiB and JSON-serializes payloads (binary typed arrays do not structured-clone).
 *      Sending a 100 MB video in one base64 message fails or spikes memory by 3–4x.
 *   2. The service worker owns the Bearer credential and fetches media from Banyan
 *      (`GET /api/v1/extension/tasks/{id}/media/{n}`). The content script never sees the
 *      credential and avoids HTTPS->HTTP mixed-content blocks on localhost Banyan servers.
 *   3. Streaming in 3 MiB raw chunks (~4 MiB base64 per IPC message) with per-chunk
 *      acknowledgements keeps peak memory bounded, stays well under 64 MiB, and keeps the
 *      MV3 service worker alive for the duration of the transfer.
 */

import type { ExtensionField, FillFile, PayloadMediaItem, TaskPayload } from "./fillers/types.js";

/** 3 MiB raw chunk -> ~4 MiB base64 string, safely below Chromium's 64 MiB IPC ceiling. */
export const MEDIA_CHUNK_BYTES = 3 * 1024 * 1024;

export interface MediaTransferMeta {
  index: number;
  filename: string;
  mime: string;
  role: string;
  kind: string;
  position: number;
}

const MIME_EXTENSIONS: Readonly<Record<string, string>> = {
  "video/mp4": ".mp4",
  "video/quicktime": ".mov",
  "video/webm": ".webm",
  "video/x-matroska": ".mkv",
  "video/avi": ".avi",
  "video/x-msvideo": ".avi",
  "image/jpeg": ".jpg",
  "image/jpg": ".jpg",
  "image/png": ".png",
  "image/webp": ".webp",
  "image/gif": ".gif",
  "image/avif": ".avif",
};

export function extensionForMime(mime: string | null | undefined, kind?: string): string {
  const clean = (mime ?? "").split(";")[0]?.trim().toLowerCase() ?? "";
  if (clean && clean in MIME_EXTENSIONS) {
    return MIME_EXTENSIONS[clean]!;
  }
  if (clean.startsWith("video/") || kind === "video") return ".mp4";
  if (clean.startsWith("image/") || kind === "image") return ".jpg";
  return ".bin";
}

export function filenameForMedia(
  item: PayloadMediaItem,
  index: number,
  responseMime?: string | null,
): string {
  const mime = responseMime || item.mime;
  const ext = extensionForMime(mime, item.kind);
  const prefix = item.role === "cover" ? "cover" : item.kind === "video" ? "video" : "media";
  return `banyan-${prefix}-${index + 1}${ext}`;
}

/**
 * Returns the 0-based indices into `payload.media` that must be downloaded for `fields`.
 * Avoids downloading unused media (e.g. bilibili/dynamic does not fill media).
 */
export function selectMediaIndicesToDownload(
  payload: TaskPayload,
  fields: readonly ExtensionField[],
): number[] {
  const wantMedia = fields.includes("media");
  const wantCover = fields.includes("cover");
  if (!wantMedia && !wantCover) return [];

  const indices: number[] = [];
  for (let i = 0; i < payload.media.length; i++) {
    const item = payload.media[i];
    if (!item) continue;
    const isCover = item.role === "cover";
    if ((isCover && wantCover) || (!isCover && wantMedia)) {
      indices.push(i);
    }
  }
  return indices;
}

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const sliceSize = 0x8000;
  for (let i = 0; i < bytes.length; i += sliceSize) {
    const chunk = bytes.subarray(i, Math.min(i + sliceSize, bytes.length));
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

export function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

/**
 * Splits a Uint8Array (or ReadableStream<Uint8Array>) into chunks of at most `chunkSize` bytes
 * and yields each chunk. Keeps memory flat for large video files.
 */
export async function* readFixedChunks(
  response: Response,
  chunkSize: number = MEDIA_CHUNK_BYTES,
): AsyncGenerator<Uint8Array> {
  if (!response.body) {
    const buf = new Uint8Array(await response.arrayBuffer());
    for (let offset = 0; offset < buf.length; offset += chunkSize) {
      yield buf.subarray(offset, Math.min(offset + chunkSize, buf.length));
    }
    return;
  }

  const reader = response.body.getReader();
  let pending = new Uint8Array(0);

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (value && value.byteLength > 0) {
        if (pending.byteLength === 0) {
          pending = value;
        } else {
          const merged = new Uint8Array(pending.byteLength + value.byteLength);
          merged.set(pending, 0);
          merged.set(value, pending.byteLength);
          pending = merged;
        }
        while (pending.byteLength >= chunkSize) {
          yield pending.subarray(0, chunkSize);
          pending = pending.subarray(chunkSize);
        }
      }
      if (done) {
        if (pending.byteLength > 0) {
          yield pending;
        }
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

interface PendingReceive {
  meta: MediaTransferMeta;
  parts: BlobPart[];
}

/**
 * Reassembles chunked media transfers into native `File` instances inside the content script.
 */
export class MediaTransferAssembler {
  private readonly active = new Map<string, PendingReceive>();
  private readonly completed: FillFile[] = [];

  start(transferId: string, meta: MediaTransferMeta): void {
    this.active.set(transferId, { meta, parts: [] });
  }

  appendChunk(transferId: string, base64: string): void {
    const entry = this.active.get(transferId);
    if (!entry) {
      throw new Error(`Unknown media transfer: ${transferId}`);
    }
    const bytes = base64ToBytes(base64);
    entry.parts.push(bytes as BlobPart);
  }

  finish(transferId: string): FillFile {
    const entry = this.active.get(transferId);
    if (!entry) {
      throw new Error(`Unknown media transfer: ${transferId}`);
    }
    this.active.delete(transferId);
    const file = new File(entry.parts, entry.meta.filename, {
      type: entry.meta.mime,
      lastModified: Date.now(),
    });
    const fillFile: FillFile = {
      file,
      role: entry.meta.role,
      kind: entry.meta.kind,
      position: entry.meta.position,
    };
    this.completed.push(fillFile);
    return fillFile;
  }

  abort(transferId: string): void {
    this.active.delete(transferId);
  }

  getFiles(): FillFile[] {
    return [...this.completed];
  }
}
