/**
 * Bilibili video upload (`member.bilibili.com/platform/upload/video/frame`) filler (docs/05 §5.2).
 *
 * Verified in P2 spike:
 *   1. `media`: First hidden video `<input type="file">`. Attaching the video starts upload
 *      and mounts the metadata form (title, description, tags).
 *   2. `title`: Video title input (native value setter + input/change; counter updates).
 *   3. `body`: Video description in Quill 1.x — synthetic paste does NOT work; use
 *      `document.execCommand("insertText")`, which preserves paragraphs.
 *   4. `tags`: Tag input — native value setter + Enter key per tag.
 *   - `cover` is NOT filled (Bilibili auto-extracts frames; custom covers open a crop modal).
 *   - Bilibili may append recommended tags automatically; left for the user to adjust.
 */

import {
  dispatchEnterKey,
  insertTextViaExecCommand,
  isEditableElement,
  setFileInputFiles,
  setNativeValue,
  sleep,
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

const VIDEO_INPUT_SELECTORS = [
  '.bcc-upload input[type="file"][accept*="video"]',
  '.upload-area input[type="file"][accept*="video"]',
  'input[type="file"][accept*="video"]',
  'input[type="file"][accept*=".mp4"]',
  '.bcc-upload input[type="file"]',
  'input[type="file"]',
] as const;

const TITLE_SELECTORS = [
  ".video-title input.input-val",
  ".title-container input.input-val",
  'input[placeholder*="标题"]',
  'input[maxlength="80"]',
  ".video-title input",
] as const;

const BODY_SELECTORS = [
  '.ql-editor[contenteditable="true"]',
  '.desc-text [contenteditable="true"]',
  '.video-desc [contenteditable="true"]',
  '[data-placeholder*="简介"][contenteditable="true"]',
  '[data-placeholder*="填写更全面"][contenteditable="true"]',
  'textarea[placeholder*="简介"]',
] as const;

const TAG_INPUT_SELECTORS = [
  ".tag-input-wrp input.input-val",
  ".tag-input input.input-val",
  'input[placeholder*="按回车键Enter创建标签"]',
  'input[placeholder*="按回车"]',
  'input[placeholder*="标签"]',
  ".video-tag input",
] as const;

function isVideoFileInput(el: HTMLInputElement): boolean {
  if (el.tagName !== "INPUT" || el.type !== "file") return false;
  const accept = (el.getAttribute("accept") ?? "").toLowerCase();
  // Avoid accidentally dropping a video into an image-only cover uploader.
  if (accept && accept.includes("image/") && !accept.includes("video") && !accept.includes(".mp4")) {
    return false;
  }
  return true;
}

export async function fillBilibiliVideo(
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

  let uploadedMedia = false;
  let mediaFailed = false;

  // 1. Media MUST go first: uploading the video reveals the title/body/tags form.
  if (requested.has("media")) {
    const expectedVideos = payload.media.filter((m) => m.role !== "cover");
    const videoFiles = normalizeFiles(files)
      .filter((f) => f.role !== "cover")
      .sort((a, b) => a.position - b.position)
      .map((f) => f.file);

    if (expectedVideos.length > 0 || videoFiles.length > 0) {
      const firstVideo = videoFiles[0];
      if (!firstVideo) {
        unfilled.push("media");
        mediaFailed = true;
      } else {
        const input = await waitForAny<HTMLInputElement>(
          doc,
          VIDEO_INPUT_SELECTORS,
          opts.waitTimeoutMs,
          opts.pollIntervalMs,
          isVideoFileInput,
        );
        if (input && setFileInputFiles(input, [firstVideo])) {
          filled.push("media");
          uploadedMedia = true;
        } else {
          unfilled.push("media");
          mediaFailed = true;
        }
      }
    }
  }

  // If video upload failed, Bilibili will not mount the follow-up metadata form; still probe
  // immediately (0ms wait) in case the form is already present, avoiding 3×waitTimeoutMs stalls.
  const formTimeout = uploadedMedia ? opts.postUploadTimeoutMs : mediaFailed ? 0 : opts.waitTimeoutMs;
  const followUpTimeout = mediaFailed ? 0 : opts.waitTimeoutMs;

  // 2. Title.
  if (requested.has("title") && payload.title && payload.title.trim().length > 0) {
    const titleInput = await waitForAny<HTMLInputElement | HTMLTextAreaElement>(
      doc,
      TITLE_SELECTORS,
      formTimeout,
      opts.pollIntervalMs,
      (el) => el.tagName === "INPUT" || el.tagName === "TEXTAREA",
    );
    if (titleInput) {
      setNativeValue(titleInput, payload.title);
      filled.push("title");
    } else {
      unfilled.push("title");
    }
  }

  // 3. Body (description — Quill 1.x requires execCommand('insertText'), NOT synthetic paste).
  if (requested.has("body") && payload.body.trim().length > 0) {
    const descEl = await waitForAny<HTMLElement>(
      doc,
      BODY_SELECTORS,
      // If title already waited for the form, reuse normal wait timeout.
      filled.includes("title") ? followUpTimeout : formTimeout,
      opts.pollIntervalMs,
    );
    if (descEl) {
      if (descEl.tagName === "TEXTAREA" || descEl.tagName === "INPUT") {
        setNativeValue(descEl as HTMLTextAreaElement, payload.body);
        filled.push("body");
      } else if (isEditableElement(descEl) && insertTextViaExecCommand(descEl, payload.body)) {
        filled.push("body");
      } else {
        unfilled.push("body");
      }
    } else {
      unfilled.push("body");
    }
  }

  // 4. Tags (enter each tag and dispatch Enter).
  if (requested.has("tags") && payload.tags.length > 0) {
    const cleanTags = payload.tags.map((t) => t.trim()).filter((t) => t.length > 0);
    if (cleanTags.length > 0) {
      const tagInput = await waitForAny<HTMLInputElement>(
        doc,
        TAG_INPUT_SELECTORS,
        filled.includes("title") || filled.includes("body") ? followUpTimeout : formTimeout,
        opts.pollIntervalMs,
        (el) => el.tagName === "INPUT" && el.type !== "file",
      );
      if (tagInput) {
        for (let i = 0; i < cleanTags.length; i++) {
          const tag = cleanTags[i];
          if (!tag) continue;
          setNativeValue(tagInput, tag, { blur: false });
          dispatchEnterKey(tagInput);
          if (i < cleanTags.length - 1) {
            await sleep(opts.stepDelayMs);
          }
        }
        tagInput.blur();
        filled.push("tags");
      } else {
        unfilled.push("tags");
      }
    }
  }

  // Cover is intentionally not filled (requires interactive crop dialog).
  if (requested.has("cover") && payload.media.some((m) => m.role === "cover")) {
    unfilled.push("cover");
  }

  return { filled, unfilled };
}
