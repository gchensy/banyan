/**
 * Bilibili dynamic (`t.bilibili.com/`) filler (docs/05 §5.2).
 *
 * Verified in P2 spike:
 *   - `body`: Dynamic composer contenteditable, filled via synthetic `paste` (`text/plain`).
 *     Tags (`#tag#`) are already composed into `payload.body` by Banyan's backend.
 *   - `media` is NOT filled (paste/drop do not accept images; upload button creates its
 *     input lazily on click and was left out of extension_fills).
 */

import { dispatchSyntheticPaste, isEditableElement, waitForAny } from "./dom.js";
import {
  resolveOptions,
  type ExtensionField,
  type FillFileInput,
  type FillOptions,
  type FillResult,
  type TaskPayload,
} from "./types.js";

const BODY_SELECTORS = [
  '.bili-rich-textarea__inner[contenteditable="true"]',
  '.bili-dyn-publishing__input [contenteditable="true"]',
  '.bili-rich-textarea [contenteditable="true"]',
  '[data-placeholder*="有什么想和大家分享"][contenteditable="true"]',
  '[role="textbox"][contenteditable="true"]',
] as const;

export async function fillBilibiliDynamic(
  doc: Document,
  payload: TaskPayload,
  fields: readonly ExtensionField[],
  _files: readonly FillFileInput[],
  options?: FillOptions,
): Promise<FillResult> {
  const opts = resolveOptions(options);
  const requested = new Set(fields);
  const filled: ExtensionField[] = [];
  const unfilled: ExtensionField[] = [];

  if (requested.has("body") && payload.body.trim().length > 0) {
    const editor = await waitForAny<HTMLElement>(
      doc,
      BODY_SELECTORS,
      opts.waitTimeoutMs,
      opts.pollIntervalMs,
      (el) => isEditableElement(el),
    );
    if (editor && dispatchSyntheticPaste(editor, { text: payload.body })) {
      filled.push("body");
    } else {
      unfilled.push("body");
    }
  }

  if (requested.has("title") && payload.title) unfilled.push("title");
  if (requested.has("tags") && payload.tags.length > 0) unfilled.push("tags");
  if (requested.has("media") && payload.media.some((m) => m.role !== "cover")) {
    unfilled.push("media");
  }
  if (requested.has("cover") && payload.media.some((m) => m.role === "cover")) {
    unfilled.push("cover");
  }

  return { filled, unfilled };
}
