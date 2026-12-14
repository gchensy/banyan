import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EXT_ROOT = path.dirname(__dirname);

function readAllTsFiles(dir: string): Array<{ file: string; content: string }> {
  const entries = readdirSync(dir, { withFileTypes: true });
  const results: Array<{ file: string; content: string }> = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...readAllTsFiles(full));
    } else if (entry.name.endsWith(".ts")) {
      results.push({ file: path.relative(EXT_ROOT, full), content: readFileSync(full, "utf8") });
    }
  }
  return results;
}

describe("manifest.json security & MV3 invariants", () => {
  const manifest = JSON.parse(readFileSync(path.join(EXT_ROOT, "manifest.json"), "utf8")) as {
    manifest_version: number;
    permissions?: string[];
    host_permissions?: string[];
    optional_host_permissions?: string[];
    content_scripts?: unknown[];
  };

  it("uses Manifest V3 with minimal permissions and no cookies/tabs/permanent content_scripts", () => {
    expect(manifest.manifest_version).toBe(3);
    expect(manifest.permissions).toEqual(["storage", "alarms", "scripting", "notifications"]);
    expect(manifest.permissions).not.toContain("cookies");
    expect(manifest.permissions).not.toContain("tabs");
    expect(manifest.content_scripts).toBeUndefined();
  });

  it("scopes host_permissions strictly to the five publish domains and uses optional_host_permissions for Banyan", () => {
    expect(manifest.host_permissions).toEqual([
      "https://creator.xiaohongshu.com/*",
      "https://x.com/*",
      "https://t.bilibili.com/*",
      "https://member.bilibili.com/*",
      "https://zhuanlan.zhihu.com/*",
    ]);
    expect(manifest.optional_host_permissions).toEqual(["http://*/*", "https://*/*"]);
  });
});

describe("fillers purity invariants (docs/05 §5.2)", () => {
  const fillerFiles = readAllTsFiles(path.join(EXT_ROOT, "src", "fillers"));

  it("has zero chrome.*, network, storage, cookie, or .click() usage in src/fillers/", () => {
    expect(fillerFiles.length).toBeGreaterThanOrEqual(6);
    for (const { file, content } of fillerFiles) {
      // Strip comments so explanatory comments mentioning chrome.* don't trip text checks.
      const code = content
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/\/\/[^\n]*/g, "");
      expect(code, `${file} must not reference chrome`).not.toMatch(/\bchrome\b/);
      expect(code, `${file} must not call fetch`).not.toMatch(/\bfetch\s*\(/);
      expect(code, `${file} must not reference XMLHttpRequest`).not.toMatch(/\bXMLHttpRequest\b/);
      expect(code, `${file} must not reference localStorage`).not.toMatch(/\blocalStorage\b/);
      expect(code, `${file} must not reference sessionStorage`).not.toMatch(/\bsessionStorage\b/);
      expect(code, `${file} must not reference indexedDB`).not.toMatch(/\bindexedDB\b/);
      expect(code, `${file} must not access document.cookie`).not.toMatch(/\bdocument\.cookie\b/);
      expect(code, `${file} must never call .click()`).not.toMatch(/\.click\s*\(/);
    }
  });
});

describe("extension-wide safety invariants", () => {
  const allSrcFiles = readAllTsFiles(path.join(EXT_ROOT, "src"));

  it("never accesses cookies anywhere in src/", () => {
    for (const { file, content } of allSrcFiles) {
      const code = content
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/\/\/[^\n]*/g, "");
      expect(code, `${file} must not read document.cookie`).not.toMatch(/\bdocument\.cookie\b/);
      expect(code, `${file} must not use chrome.cookies`).not.toMatch(/\bchrome\.cookies\b/);
    }
  });

  it("ensures popup.css preserves [hidden] even on flex containers like .stack and .task-list", () => {
    const css = readFileSync(path.join(EXT_ROOT, "src", "popup", "popup.css"), "utf8");
    expect(css).toMatch(/\[hidden\]\s*\{[^}]*display:\s*none\s*!important\s*;/);
  });
});

describe("i18n message catalogs (_locales)", () => {
  type Catalog = Record<string, { message: string; placeholders?: Record<string, { content: string }> }>;
  const en = JSON.parse(
    readFileSync(path.join(EXT_ROOT, "_locales", "en", "messages.json"), "utf8"),
  ) as Catalog;
  const zh = JSON.parse(
    readFileSync(path.join(EXT_ROOT, "_locales", "zh_CN", "messages.json"), "utf8"),
  ) as Catalog;

  it("keeps identical keys, non-empty messages, and matching placeholders in en and zh_CN", () => {
    const enKeys = Object.keys(en).sort();
    const zhKeys = Object.keys(zh).sort();
    expect(zhKeys).toEqual(enKeys);

    for (const key of enKeys) {
      expect(en[key]?.message.trim().length, `en.${key} is empty`).toBeGreaterThan(0);
      expect(zh[key]?.message.trim().length, `zh_CN.${key} is empty`).toBeGreaterThan(0);

      const enPlaceholders = Object.keys(en[key]?.placeholders ?? {}).sort();
      const zhPlaceholders = Object.keys(zh[key]?.placeholders ?? {}).sort();
      expect(zhPlaceholders, `placeholder mismatch on ${key}`).toEqual(enPlaceholders);
    }
  });
});
