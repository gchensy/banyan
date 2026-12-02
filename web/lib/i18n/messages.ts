/**
 * UI copy in Simplified Chinese and English. `zh-CN` is the source of truth for the key
 * structure; `en` must provide every key (enforced by the type). Placeholders use {name} and are
 * filled by `t(key, vars)`.
 */

export const LOCALES = ["zh-CN", "en"] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = "zh-CN";
/** A stored choice wins over the system language (docs/10 §1: default follows the system). */
export const LOCALE_STORAGE_KEY = "banyan:locale";

const zhCN = {
  common: {
    appName: "Banyan",
    tagline: "一稿多发的自媒体管理",
    language: "语言",
    back: "返回",
    soon: "即将推出",
  },
  nav: {
    main: "主导航",
    overview: "总览",
    contents: "内容",
  },
  overview: {
    title: "总览",
    subtitle: "本周发布、待办与选题建议会出现在这里。",
  },
  contents: {
    title: "内容",
    subtitle: "母稿与各平台变体。",
    sample: "示例内容 #{id}",
  },
  editor: {
    title: "内容 #{id}",
    subtitle: "三栏编辑器：母稿、变体、校验。",
    master: "母稿",
    variants: "变体",
    checks: "检查",
  },
  notFound: {
    title: "页面不存在",
    body: "没有与 {path} 对应的页面。",
    home: "回到总览",
  },
};

type Messages<T> = { [K in keyof T]: T[K] extends string ? string : Messages<T[K]> };
type Leaves<T, P extends string = ""> = {
  [K in keyof T & string]: T[K] extends string ? `${P}${K}` : Leaves<T[K], `${P}${K}.`>;
}[keyof T & string];
/** Every dot-separated key, so a typo in `t("…")` fails the type check instead of rendering the key. */
export type MessageKey = Leaves<typeof zhCN>;

const en: Messages<typeof zhCN> = {
  common: {
    appName: "Banyan",
    tagline: "One draft, every platform",
    language: "Language",
    back: "Back",
    soon: "Coming soon",
  },
  nav: {
    main: "Main navigation",
    overview: "Overview",
    contents: "Contents",
  },
  overview: {
    title: "Overview",
    subtitle: "This week's posts, to-dos and topic suggestions will show up here.",
  },
  contents: {
    title: "Contents",
    subtitle: "Master drafts and their per-platform variants.",
    sample: "Sample content #{id}",
  },
  editor: {
    title: "Content #{id}",
    subtitle: "Three-column editor: master, variants, checks.",
    master: "Master",
    variants: "Variants",
    checks: "Checks",
  },
  notFound: {
    title: "Page not found",
    body: "Nothing lives at {path}.",
    home: "Back to overview",
  },
};

export const MESSAGES: Record<Locale, Messages<typeof zhCN>> = { "zh-CN": zhCN, en };
