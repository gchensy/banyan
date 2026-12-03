/**
 * The editor's instant counterpart of `backend/banyan/platforms/rules.py`: how a variant's body is
 * composed (in-body tags appended) and counted, so the count bar and the preview follow every
 * keystroke. The server stays the judge: once the debounced `POST …/validate` answers for the text
 * on screen, its `word_count` and `rendered_body` replace these (docs/05 §3). This only bridges
 * the keystrokes in between.
 */

import type { Schemas } from "./api";

export type ContentRules = Schemas["ContentRulesOut"];
export type TagSyntax = ContentRules["tag_syntax"];

const TAG_EDGES = /^[#＃\s]+|[#＃\s]+$/g;

/** Tags are stored without their syntax: `#开源#` and `#开源` are both `开源`. */
export function normaliseTag(raw: string): string {
  return raw.replace(TAG_EDGES, "");
}

/**
 * Close to Python's `str.casefold()`, which the backend compares tags with: upper-casing first
 * folds the special cases (`ß` → `SS` → `ss`) that `toLowerCase()` alone keeps apart.
 */
function fold(text: string): string {
  return text.toUpperCase().toLowerCase();
}

/** Normalised, non-empty, de-duplicated ignoring case; the first spelling wins. */
export function cleanTags(tags: readonly string[]): string[] {
  const seen = new Set<string>();
  const words: string[] = [];
  for (const tag of tags) {
    const word = normaliseTag(tag);
    if (word && !seen.has(fold(word))) {
      seen.add(fold(word));
      words.push(word);
    }
  }
  return words;
}

export function renderTag(word: string, syntax: TagSyntax): string {
  return syntax === "hash_wrapped" ? `#${word}#` : `#${word}`;
}

/** The body exactly as it will be posted: `hash` / `hash_wrapped` platforms get the tags appended. */
export function composeBody(body: string, tags: readonly string[], syntax: TagSyntax): string {
  if (syntax === "list") return body;
  const rendered = cleanTags(tags)
    .map((word) => renderTag(word, syntax))
    .filter((tag) => !body.includes(tag))
    .join(" ");
  if (!rendered) return body;
  return body.trim() ? `${body.trimEnd()}\n\n${rendered}` : rendered;
}

/** Characters as Chinese platforms count them: code points after NFC normalisation. */
export function plainLength(text: string): number {
  return Array.from(text.normalize("NFC")).length;
}

// twitter-text v3: most of Latin, punctuation and a few general-punctuation ranges weigh 1, everything
// else (CJK included) 2, an emoji 2 and any URL 23.
const LIGHT_RANGES: readonly [number, number][] = [
  [0, 4351],
  [8192, 8205],
  [8208, 8223],
  [8242, 8247],
];
const URL_LENGTH = 23;
// URLs as X shortens them. twitter-text knows every TLD; bare domains here only for common endings,
// so a rarer one counts as text until the server's answer arrives (see the module comment).
const URL_PATTERN =
  /\bhttps?:\/\/[^\s<>"]+|\b(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|app|ai|co|me|cn|info|xyz|tech|so|sh|gg|tv)\b(?:\/[^\s<>"]*)?/gi;
const EMOJI = /\p{Extended_Pictographic}|\p{Regional_Indicator}/u;

function codePointWeight(char: string): number {
  const code = char.codePointAt(0) ?? 0;
  return LIGHT_RANGES.some(([start, end]) => code >= start && code <= end) ? 1 : 2;
}

const segmenter = typeof Intl !== "undefined" && "Segmenter" in Intl ? new Intl.Segmenter() : null;

function weightedRun(text: string): number {
  if (!segmenter) return Array.from(text).reduce((sum, char) => sum + codePointWeight(char), 0);
  let total = 0;
  for (const { segment } of segmenter.segment(text)) {
    total += EMOJI.test(segment) ? 2 : Array.from(segment).reduce((sum, char) => sum + codePointWeight(char), 0);
  }
  return total;
}

/** X's weighted length. */
export function xWeightedLength(text: string): number {
  const normalised = text.normalize("NFC");
  let total = 0;
  let last = 0;
  for (const match of normalised.matchAll(URL_PATTERN)) {
    total += weightedRun(normalised.slice(last, match.index)) + URL_LENGTH;
    last = (match.index ?? 0) + match[0].length;
  }
  return total + weightedRun(normalised.slice(last));
}

export function countText(text: string, counter: ContentRules["body_counter"]): number {
  return counter === "x_weighted" ? xWeightedLength(text) : plainLength(text);
}
