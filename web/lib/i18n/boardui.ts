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
};

const TABLES: Record<Locale, Record<string, string>> = { "zh-CN": ZH_CN, en: {} };

export function translateBoardUI(locale: Locale, text: string): string {
  return TABLES[locale][text] ?? text;
}
