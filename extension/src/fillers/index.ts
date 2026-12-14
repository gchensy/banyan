/**
 * Filler registry keyed by `${platform}:${content_type}`, matching backend
 * `PLATFORMS[platform].content_types[content_type].extension_fills` (docs/02 §4, docs/05 §5.2).
 */

import { fillBilibiliArticle } from "./bilibili-article.js";
import { fillBilibiliDynamic } from "./bilibili-dynamic.js";
import { fillBilibiliVideo } from "./bilibili-video.js";
import { fillFallback } from "./fallback.js";
import type {
  ExtensionField,
  FillerFn,
  FillFileInput,
  FillOptions,
  FillResult,
  TaskPayload,
} from "./types.js";
import { fillXPost } from "./x-post.js";
import { fillXiaohongshuDynamic } from "./xiaohongshu-dynamic.js";
import { fillZhihuArticle } from "./zhihu-article.js";

export type {
  ContentType,
  ExtensionField,
  FillerFn,
  FillFile,
  FillFileInput,
  FillOptions,
  FillResult,
  PayloadMediaItem,
  TaskPayload,
} from "./types.js";
export { markdownToHtml } from "./markdown.js";
export { fillXPost } from "./x-post.js";
export { fillXiaohongshuDynamic } from "./xiaohongshu-dynamic.js";
export { fillZhihuArticle } from "./zhihu-article.js";
export { fillBilibiliVideo } from "./bilibili-video.js";
export { fillBilibiliArticle } from "./bilibili-article.js";
export { fillBilibiliDynamic } from "./bilibili-dynamic.js";
export { fillFallback } from "./fallback.js";

const FILLER_MAP: Readonly<Record<string, FillerFn>> = {
  // X uses the same compose/post dialog for both dynamic and video posts.
  "x:dynamic": fillXPost,
  "x:video": fillXPost,
  "x:post": fillXPost,
  // Bilibili has distinct publish pages and editors per content type.
  "bilibili:video": fillBilibiliVideo,
  "bilibili:article": fillBilibiliArticle,
  "bilibili:dynamic": fillBilibiliDynamic,
  // Verified real-host fillers for Zhihu article and Xiaohongshu image-note.
  "zhihu:article": fillZhihuArticle,
  "xiaohongshu:dynamic": fillXiaohongshuDynamic,
};

export function fillerKey(platform: string, contentType: string): string {
  return `${platform.toLowerCase()}:${contentType.toLowerCase()}`;
}

export function getFiller(platform: string, contentType: string): FillerFn {
  return FILLER_MAP[fillerKey(platform, contentType)] ?? fillFallback;
}

export function hasFiller(platform: string, contentType: string): boolean {
  return fillerKey(platform, contentType) in FILLER_MAP;
}

/**
 * Channel-agnostic fill entry point (extension/README.md):
 * fills the requested `fields` of `payload` into `doc` using `files` and returns
 * which fields were filled vs left unfilled for manual copy-guidance.
 */
export async function fill(
  doc: Document,
  payload: TaskPayload,
  fields: readonly ExtensionField[] = payload.fields,
  files: readonly FillFileInput[] = [],
  options?: FillOptions,
): Promise<FillResult> {
  const filler = getFiller(payload.platform, payload.content_type);
  return filler(doc, payload, fields, files, options);
}
