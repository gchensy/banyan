/**
 * Bilibili article (`member.bilibili.com/platform/upload/text/edit` -> `/text/new-edit`)
 * filler (docs/05 §5.2).
 *
 * Verified in P2 & real-host spikes:
 *   - The editor lives inside a same-origin `/york/read-editor` iframe (or may be passed
 *     directly as the iframe's Document).
 *   - `title`: `textarea.title-input__inner` (native value setter; page caps at 50 chars).
 *   - `body`: TipTap / ProseMirror editor, filled via synthetic `paste` with `text/html`
 *     (converted cleanly from Markdown) and `text/plain`.
 *   - `media`: Non-cover inline images pasted into `.ProseMirror` via synthetic file `paste`
 *     (`clipboardData.files`), which Bilibili's `eva3-editor` uploads directly to `i0.hdslb.com`.
 *   - `tags` / `cover` are NOT filled (topics use a search picker; cover is optional).
 */

import {
  dispatchSyntheticFilePaste,
  dispatchSyntheticPaste,
  findSameOriginIframeDocuments,
  isEditableElement,
  queryFirst,
  setNativeValue,
  sleep,
} from "./dom.js";
import { markdownToHtml } from "./markdown.js";
import {
  normalizeFiles,
  resolveOptions,
  type ExtensionField,
  type FillFileInput,
  type FillOptions,
  type FillResult,
  type TaskPayload,
} from "./types.js";

const EDITOR_IFRAME_HINT = "/york/read-editor";

const TITLE_SELECTORS = [
  "textarea.title-input__inner",
  'textarea[placeholder*="标题"]',
  'input[placeholder*="标题"]',
  ".title-input textarea",
  ".title-input input",
] as const;

const BODY_SELECTORS = [
  '.ProseMirror[contenteditable="true"]',
  '.tiptap[contenteditable="true"]',
  '[role="textbox"][contenteditable="true"]',
  '[contenteditable="true"]',
] as const;

function candidateDocuments(rootDoc: Document): Document[] {
  return [rootDoc, ...findSameOriginIframeDocuments(rootDoc, EDITOR_IFRAME_HINT)];
}

async function waitForInEditorDocs<T extends Element>(
  rootDoc: Document,
  selectors: readonly string[],
  timeoutMs: number,
  pollIntervalMs: number,
  predicate?: (el: T) => boolean,
): Promise<T | null> {
  const searchOnce = (): T | null => {
    for (const d of candidateDocuments(rootDoc)) {
      const found = queryFirst<T>(d, selectors, predicate);
      if (found) return found;
    }
    return null;
  };

  const immediate = searchOnce();
  if (immediate || timeoutMs <= 0) return immediate;

  const deadline = Date.now() + timeoutMs;
  const interval = Math.max(10, pollIntervalMs);
  while (Date.now() < deadline) {
    await sleep(Math.min(interval, Math.max(1, deadline - Date.now())));
    const found = searchOnce();
    if (found) return found;
  }
  return null;
}

export async function fillBilibiliArticle(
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

  // 1. Title.
  if (requested.has("title") && payload.title && payload.title.trim().length > 0) {
    const titleEl = await waitForInEditorDocs<HTMLTextAreaElement | HTMLInputElement>(
      doc,
      TITLE_SELECTORS,
      opts.waitTimeoutMs,
      opts.pollIntervalMs,
      (el) => el.tagName === "TEXTAREA" || el.tagName === "INPUT",
    );
    if (titleEl) {
      setNativeValue(titleEl, payload.title);
      if (titleEl.maxLength > 0 && payload.title.length > titleEl.maxLength) {
        notes.push(
          `Title length (${payload.title.length}) exceeds page limit (${titleEl.maxLength}).`,
        );
      }
      filled.push("title");
    } else {
      unfilled.push("title");
    }
  }

  let editorEl: HTMLElement | null = null;

  // 2. Body (Markdown -> sanitized HTML -> synthetic paste into ProseMirror / TipTap).
  if (requested.has("body") && payload.body.trim().length > 0) {
    editorEl = await waitForInEditorDocs<HTMLElement>(
      doc,
      BODY_SELECTORS,
      opts.waitTimeoutMs,
      opts.pollIntervalMs,
      (el) => isEditableElement(el),
    );
    if (editorEl) {
      const html = markdownToHtml(payload.body);
      if (dispatchSyntheticPaste(editorEl, { text: payload.body, html })) {
        filled.push("body");
      } else {
        unfilled.push("body");
      }
    } else {
      unfilled.push("body");
    }
  }

  // 3. Inline images via synthetic file paste into TipTap / ProseMirror.
  if (requested.has("media")) {
    const expectedImages = payload.media.filter((m) => m.role !== "cover" && m.kind === "image");
    const imageFiles = normalizeFiles(files)
      .filter((f) => f.role !== "cover" && f.kind === "image")
      .sort((a, b) => a.position - b.position)
      .map((f) => f.file);

    if (expectedImages.length > 0 || imageFiles.length > 0) {
      if (imageFiles.length === 0) {
        unfilled.push("media");
      } else {
        if (!editorEl) {
          editorEl = await waitForInEditorDocs<HTMLElement>(
            doc,
            BODY_SELECTORS,
            opts.waitTimeoutMs,
            opts.pollIntervalMs,
            (el) => isEditableElement(el),
          );
        }
        const partialDownload =
          expectedImages.length > 0 && imageFiles.length < expectedImages.length;

        if (!editorEl) {
          unfilled.push("media");
        } else {
          let pastedAll = true;
          for (let i = 0; i < imageFiles.length; i++) {
            const file = imageFiles[i];
            if (!file) continue;
            if (i > 0 || filled.includes("body")) {
              await sleep(opts.stepDelayMs);
            }
            if (!dispatchSyntheticFilePaste(editorEl, [file])) {
              pastedAll = false;
            }
          }
          if (pastedAll && !partialDownload) {
            filled.push("media");
          } else {
            unfilled.push("media");
          }
        }
      }
    }
  }

  // Unsupported fields if explicitly requested with content.
  if (requested.has("tags") && payload.tags.length > 0) unfilled.push("tags");
  if (requested.has("cover") && payload.media.some((m) => m.role === "cover")) {
    unfilled.push("cover");
  }

  return notes.length > 0 ? { filled, unfilled, notes } : { filled, unfilled };
}
