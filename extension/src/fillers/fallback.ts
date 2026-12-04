/**
 * Fallback filler for platforms or content types with empty `extension_fills`
 * (e.g. xiaohongshu, zhihu — docs/05 §5.2).
 *
 * Leaves the page untouched and reports any requested fields as `unfilled` so
 * Banyan's Publish Center shows copy-guidance cleanly.
 */

import type {
  ExtensionField,
  FillFileInput,
  FillOptions,
  FillResult,
  TaskPayload,
} from "./types.js";

export async function fillFallback(
  _doc: Document,
  _payload: TaskPayload,
  fields: readonly ExtensionField[],
  _files: readonly FillFileInput[],
  _options?: FillOptions,
): Promise<FillResult> {
  return {
    filled: [],
    unfilled: [...fields],
  };
}
