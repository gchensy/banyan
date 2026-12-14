/**
 * Xiaohongshu (RED) image-note (`creator.xiaohongshu.com/publish/publish?from=menu&target=image`)
 * filler for `dynamic` content type (docs/05 §5.2).
 *
 * Verified against live logged-in Xiaohongshu creator studio:
 *   1. `media`: `input.upload-input[accept*=".jpg"]` (multiple, up to 18 images). Uploading
 *      at least one image mounts the note editor form (title + ProseMirror body).
 *   2. `title`: `input.d-text[placeholder*="标题"]` (native value setter + input/change; max 20).
 *   3. `body`: TipTap / ProseMirror `.tiptap.ProseMirror[contenteditable="true"]`, filled via
 *      synthetic `paste` (`text/plain`), preserving newlines and `#tag#` tags already composed
 *      by Banyan's backend.
 *   - Never calls `.click()`, never clicks publish/submit or save-draft buttons.
 */

import {
  dispatchSyntheticPaste,
  isEditableElement,
  setFileInputFiles,
  setNativeValue,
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

const MAX_IMAGES = 18;
const XHS_TITLE_MAX = 20;

const IMAGE_INPUT_SELECTORS = [
  'input.upload-input[accept*=".jpg"]',
  'input.upload-input[accept*=".png"]',
  'input.upload-input[accept*="image"]',
  '.img-list input[type="file"][accept*=".jpg"]',
  '.upload-wrapper input[type="file"][accept*=".jpg"]',
  'input[type="file"][accept*=".jpg"]',
  'input[type="file"][accept*="image"]',
] as const;

const TITLE_SELECTORS = [
  'input.d-text[placeholder*="标题"]',
  '.edit-container input[placeholder*="标题"]',
  'input[placeholder*="填写标题"]',
  'input[placeholder*="标题"]',
] as const;

const BODY_SELECTORS = [
  '.publish-page-content-base .tiptap.ProseMirror[contenteditable="true"]',
  '.edit-container .tiptap.ProseMirror[contenteditable="true"]',
  '.tiptap.ProseMirror[contenteditable="true"]',
  '.ProseMirror[contenteditable="true"]',
  '#post-textarea[contenteditable="true"]',
  '[contenteditable="true"]',
] as const;

function isXhsImageFileInput(el: HTMLInputElement): boolean {
  if (el.tagName !== "INPUT" || el.type !== "file") return false;
  const accept = (el.getAttribute("accept") ?? "").toLowerCase();
  // Exclude video-only uploader (.mp4/.mov) and document attachment uploader (.pdf/.doc).
  if (accept.includes(".mp4") || accept.includes("video")) return false;
  if (accept.includes(".pdf") || accept.includes(".docx") || accept.includes(".pptx")) return false;
  return accept.includes(".jpg") || accept.includes(".png") || accept.includes("image");
}

export async function fillXiaohongshuDynamic(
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

  let uploadedMedia = false;
  let mediaFailed = false;

  // 1. Media MUST go first: uploading images mounts the title/body form.
  if (requested.has("media")) {
    const expectedImages = payload.media.filter((m) => m.role !== "cover" && m.kind === "image");
    const imageFiles = normalizeFiles(files)
      .filter((f) => f.role !== "cover" && f.kind === "image")
      .sort((a, b) => a.position - b.position)
      .map((f) => f.file);

    if (expectedImages.length > 0 || imageFiles.length > 0) {
      if (imageFiles.length === 0) {
        unfilled.push("media");
        mediaFailed = true;
      } else {
        const input = await waitForAny<HTMLInputElement>(
          doc,
          IMAGE_INPUT_SELECTORS,
          opts.waitTimeoutMs,
          opts.pollIntervalMs,
          isXhsImageFileInput,
        );
        const toAttach = imageFiles.slice(0, MAX_IMAGES);
        const partialDownload =
          expectedImages.length > 0 &&
          imageFiles.length < Math.min(expectedImages.length, MAX_IMAGES);

        if (input && setFileInputFiles(input, toAttach) && !partialDownload) {
          filled.push("media");
          uploadedMedia = true;
        } else {
          unfilled.push("media");
          mediaFailed = true;
        }
      }
    }
  }

  // Wait longer for the post-upload editor form when media was just attached.
  const formTimeoutMs = uploadedMedia
    ? opts.postUploadTimeoutMs
    : mediaFailed
      ? Math.min(opts.waitTimeoutMs, 500)
      : opts.waitTimeoutMs;

  // 2. Title.
  if (requested.has("title") && payload.title && payload.title.trim().length > 0) {
    const titleEl = await waitForAny<HTMLInputElement | HTMLTextAreaElement>(
      doc,
      TITLE_SELECTORS,
      formTimeoutMs,
      opts.pollIntervalMs,
      (el) => el.tagName === "INPUT" || el.tagName === "TEXTAREA",
    );
    if (titleEl) {
      setNativeValue(titleEl, payload.title);
      if (payload.title.length > XHS_TITLE_MAX) {
        notes.push(
          `Title length (${payload.title.length}) exceeds Xiaohongshu limit (${XHS_TITLE_MAX}).`,
        );
      }
      filled.push("title");
    } else {
      unfilled.push("title");
    }
  }

  // 3. Body (TipTap / ProseMirror synthetic text/plain paste; includes `#tag#` tags).
  if (requested.has("body") && payload.body.trim().length > 0) {
    const editorEl = await waitForAny<HTMLElement>(
      doc,
      BODY_SELECTORS,
      uploadedMedia ? opts.waitTimeoutMs : formTimeoutMs,
      opts.pollIntervalMs,
      (el) => isEditableElement(el),
    );
    if (editorEl) {
      if (dispatchSyntheticPaste(editorEl, { text: payload.body })) {
        filled.push("body");
      } else {
        unfilled.push("body");
      }
    } else {
      unfilled.push("body");
    }
  }

  // Unsupported fields if explicitly requested with content.
  if (requested.has("tags") && payload.tags.length > 0) unfilled.push("tags");
  if (requested.has("cover") && payload.media.some((m) => m.role === "cover")) {
    unfilled.push("cover");
  }

  return notes.length > 0 ? { filled, unfilled, notes } : { filled, unfilled };
}
