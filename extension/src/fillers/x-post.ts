/**
 * X (x.com/compose/post) filler for `dynamic` and `video` content types (docs/05 §5.2).
 *
 * Verified in P2 spike:
 *   - `body`: Draft.js composer inside `[role=dialog]` (`tweetTextarea_0`), filled via
 *     synthetic `paste` (`text/plain`). Preserves newlines, URLs, and #tags.
 *   - `media`: `input[data-testid=fileInput]`, up to 4 images or 1 video via DataTransfer.
 *   - Threads are NOT filled (clicking "Add" clears the composer); left for manual copy.
 *   - Never presses Enter or clicks Post/Tweet.
 */

import {
  dispatchSyntheticPaste,
  isEditableElement,
  setFileInputFiles,
  waitForAny,
} from "./dom.js";
import {
  normalizeFiles,
  resolveOptions,
  type ExtensionField,
  type FillFileInput,
  type FillOptions,
  type FillResult,
  type TaskPayload,
} from "./types.js";

const BODY_SELECTORS = [
  '[role="dialog"] [data-testid="tweetTextarea_0"][contenteditable="true"]',
  '[role="dialog"] [data-testid="tweetTextarea_0"] [contenteditable="true"]',
  '[role="dialog"] [data-testid="tweetTextarea_0"]',
  '[data-testid="tweetTextarea_0"][contenteditable="true"]',
  '[data-testid="tweetTextarea_0"] [contenteditable="true"]',
  '[data-testid="tweetTextarea_0"]',
  '[role="dialog"] [role="textbox"][contenteditable="true"]',
] as const;

const MEDIA_INPUT_SELECTORS = [
  '[role="dialog"] input[data-testid="fileInput"]',
  'input[data-testid="fileInput"]',
  '[role="dialog"] input[type="file"]',
] as const;

function resolveEditableTarget(el: Element): HTMLElement {
  if (isEditableElement(el)) return el;
  const nested = el.querySelector<HTMLElement>('[contenteditable="true"]');
  if (nested) return nested;
  return el as HTMLElement;
}

export async function fillXPost(
  doc: Document,
  payload: TaskPayload,
  fields: readonly ExtensionField[],
  files: readonly FillFileInput[],
  options?: FillOptions,
): Promise<FillResult> {
  const opts = resolveOptions(options);
  const requested = new Set(fields);
  const filled: ExtensionField[] = [];
  const unfilled: ExtensionField[] = [];
  const notes: string[] = [];

  // 1. Body (first post; tags are already composed into payload.body by backend).
  if (requested.has("body") && payload.body.trim().length > 0) {
    const rawTarget = await waitForAny(
      doc,
      BODY_SELECTORS,
      opts.waitTimeoutMs,
      opts.pollIntervalMs,
    );
    if (rawTarget) {
      const editor = resolveEditableTarget(rawTarget);
      if (dispatchSyntheticPaste(editor, { text: payload.body })) {
        filled.push("body");
      } else {
        unfilled.push("body");
      }
    } else {
      unfilled.push("body");
    }
  }

  // 2. Media (non-cover attachments: up to 4 images for dynamic, or 1 video).
  if (requested.has("media")) {
    const expectedPayloadMedia = payload.media.filter((m) => m.role !== "cover");
    const mediaFiles = normalizeFiles(files)
      .filter((f) => f.role !== "cover")
      .sort((a, b) => a.position - b.position)
      .map((f) => f.file);

    if (expectedPayloadMedia.length > 0 || mediaFiles.length > 0) {
      if (mediaFiles.length === 0) {
        unfilled.push("media");
      } else {
        const input = await waitForAny<HTMLInputElement>(
          doc,
          MEDIA_INPUT_SELECTORS,
          opts.waitTimeoutMs,
          opts.pollIntervalMs,
          (el) => el.tagName === "INPUT" && el.type === "file",
        );
        const maxCount = payload.content_type === "video" ? 1 : 4;
        const toAttach = mediaFiles.slice(0, maxCount);
        const partialDownload =
          expectedPayloadMedia.length > 0 &&
          mediaFiles.length < Math.min(expectedPayloadMedia.length, maxCount);

        if (input && setFileInputFiles(input, toAttach) && !partialDownload) {
          filled.push("media");
        } else {
          unfilled.push("media");
        }
      }
    }
  }

  // Report any unsupported fields that were explicitly requested with content.
  if (requested.has("title") && payload.title) unfilled.push("title");
  if (requested.has("tags") && payload.tags.length > 0) unfilled.push("tags");
  if (requested.has("cover") && payload.media.some((m) => m.role === "cover")) {
    unfilled.push("cover");
  }

  if (payload.thread && payload.thread.length > 0) {
    notes.push("X thread replies are left for manual copy (docs/05 §5.2).");
  }

  return notes.length > 0 ? { filled, unfilled, notes } : { filled, unfilled };
}
