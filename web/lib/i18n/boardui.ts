import type { Locale } from "./messages";

/**
 * BoardUI components carry English source copy and pass it through `useTemplateCopy()`; this table
 * translates it, so those strings go through the i18n layer too. English needs no entries. Add a
 * line when a newly used BoardUI component shows English in the zh-CN UI.
 */
const ZH_CN: Record<string, string> = {
  Theme: "主题",
  "Light mode": "浅色模式",
  "Dark mode": "深色模式",
  "Use light mode": "使用浅色模式",
  "Use dark mode": "使用深色模式",
  // date-picker
  "Select date": "选择日期",
  Date: "日期",
  Cancel: "取消",
  Apply: "确定",
  // pagination
  Pagination: "分页",
  Previous: "上一页",
  Next: "下一页",
};

/** Copy with a number in it, which an exact-match table can't hold. */
const ZH_CN_PATTERNS: [RegExp, string][] = [[/^Go to page (\d+)$/, "转到第 $1 页"]];

const TABLES: Record<Locale, Record<string, string>> = { "zh-CN": ZH_CN, en: {} };
const PATTERNS: Record<Locale, [RegExp, string][]> = { "zh-CN": ZH_CN_PATTERNS, en: [] };

export function translateBoardUI(locale: Locale, text: string): string {
  const exact = TABLES[locale][text];
  if (exact !== undefined) return exact;
  for (const [pattern, replacement] of PATTERNS[locale]) {
    if (pattern.test(text)) return text.replace(pattern, replacement);
  }
  return text;
}
