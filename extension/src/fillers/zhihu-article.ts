/**
 * Zhihu article (`zhuanlan.zhihu.com/write`) filler (docs/05 §5.2).
 *
 * Verified against live logged-in Zhihu column editor:
 *   - `title`: `label.WriteIndex-titleInput textarea` / `textarea[placeholder*="标题"]`
 *     (React controlled textarea; max 100 chars).
 *   - `body`: Draft.js `.public-DraftEditor-content[contenteditable="true"]`, filled via
 *     synthetic `paste` carrying sanitized HTML (converted from Markdown) and `text/plain`.
 *   - `media`: Inline image `<input type="file" accept="image/webp,...">` directly inside
 *     `.PostEditor` (supports multiple images; strictly skips the sibling `.pdf,.md` document
 *     import input and the `.UploadPicture-input` cover uploader).
 *   - `tags` / `cover` are NOT filled (topics use a search picker; cover is separate).
 *   - Never clicks publish/submit buttons.
 */

import {
  dispatchSyntheticPaste,
  isEditableElement,
  setFileInputFiles,
  setNativeValue,
  waitForAny,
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

const TITLE_SELECTORS = [
  "label.WriteIndex-titleInput textarea",
  'textarea[placeholder*="标题"]',
  ".WriteIndex-titleInput textarea",
  ".WriteIndex textarea",
] as const;

const BODY_SELECTORS = [
  '.PostEditor .public-DraftEditor-content[contenteditable="true"]',
  '.public-DraftEditor-content[contenteditable="true"]',
  '.DraftEditor-root [contenteditable="true"]',
  '.PostEditor [contenteditable="true"]',
  '[role="textbox"][contenteditable="true"]',
] as const;

const INLINE_IMAGE_INPUT_SELECTORS = [
  '.PostEditor input[type="file"][accept*="image/"]',
  '.PostEditor-wrapper input[type="file"][accept*="image/"]',
  'input[type="file"][accept*="image/webp"]',
  'input[type="file"][accept*="image/"]',
] as const;

function isZhihuInlineImageInput(el: HTMLInputElement): boolean {
  if (el.tagName !== "INPUT" || el.type !== "file") return false;
  // Never touch the cover uploader (`input.UploadPicture-input`).
  if (el.classList.contains("UploadPicture-input")) return false;
  const accept = (el.getAttribute("accept") ?? "").toLowerCase();
  // Require explicit image MIME accept and exclude the document-import input (.pdf, .md, .docx).
  if (!accept.includes("image/")) return false;
  if (accept.includes(".pdf") || accept.includes(".docx") || accept.includes(".md")) return false;
  return true;
}

export async function fillZhihuArticle(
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
    const titleEl = await waitForAny<HTMLTextAreaElement | HTMLInputElement>(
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

  // 2. Body (Markdown -> sanitized HTML -> synthetic paste into Draft.js).
  if (requested.has("body") && payload.body.trim().length > 0) {
    const editorEl = await waitForAny<HTMLElement>(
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

  // 3. Inline images via `.PostEditor` hidden image file input.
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
        const input = await waitForAny<HTMLInputElement>(
          doc,
          INLINE_IMAGE_INPUT_SELECTORS,
          opts.waitTimeoutMs,
          opts.pollIntervalMs,
          isZhihuInlineImageInput,
        );
        const partialDownload =
          expectedImages.length > 0 && imageFiles.length < expectedImages.length;

        if (input && setFileInputFiles(input, imageFiles) && !partialDownload) {
          filled.push("media");
        } else {
          unfilled.push("media");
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
