import js from "@eslint/js";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  {
    ignores: ["dist/**", "node_modules/**", "spike/**"],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["src/**/*.ts", "tests/**/*.ts"],
    languageOptions: {
      globals: {
        ...globals.browser,
        chrome: "readonly",
      },
    },
    rules: {
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
      "@typescript-eslint/consistent-type-imports": ["error", { prefer: "type-imports" }],
    },
  },
  // Fillers must stay strictly pure DOM modules: zero chrome.*, network, or storage access (docs/05 §5.2).
  {
    files: ["src/fillers/**/*.ts"],
    rules: {
      "no-restricted-globals": [
        "error",
        { name: "chrome", message: "Fillers must not access chrome.* APIs (docs/05 §5.2)." },
        { name: "browser", message: "Fillers must not access WebExtension browser.* APIs." },
        { name: "fetch", message: "Fillers must not perform network requests." },
        { name: "XMLHttpRequest", message: "Fillers must not perform network requests." },
        { name: "WebSocket", message: "Fillers must not perform network requests." },
        { name: "localStorage", message: "Fillers must not access browser storage." },
        { name: "sessionStorage", message: "Fillers must not access browser storage." },
        { name: "indexedDB", message: "Fillers must not access browser storage." },
      ],
      "no-restricted-properties": [
        "error",
        {
          object: "document",
          property: "cookie",
          message: "Banyan extension must never read or write cookies (docs/11 §1).",
        },
        {
          object: "window",
          property: "chrome",
          message: "Fillers must not access chrome.* APIs (docs/05 §5.2).",
        },
        {
          object: "globalThis",
          property: "chrome",
          message: "Fillers must not access chrome.* APIs (docs/05 §5.2).",
        },
        {
          object: "window",
          property: "fetch",
          message: "Fillers must not perform network requests.",
        },
        {
          object: "window",
          property: "localStorage",
          message: "Fillers must not access browser storage.",
        },
        {
          object: "window",
          property: "sessionStorage",
          message: "Fillers must not access browser storage.",
        },
      ],
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["../*"],
              message: "Fillers must remain self-contained under src/fillers/ without importing extension runtime modules.",
            },
          ],
        },
      ],
    },
  },
  // Extension-wide guardrail: never touch cookies anywhere in src/.
  {
    files: ["src/**/*.ts"],
    rules: {
      "no-restricted-properties": [
        "error",
        {
          object: "document",
          property: "cookie",
          message: "Banyan extension must never read or write cookies (docs/11 §1).",
        },
        {
          object: "chrome",
          property: "cookies",
          message: "Banyan extension must never use chrome.cookies (docs/11 §1).",
        },
      ],
    },
  },
  {
    files: ["scripts/**/*.mjs"],
    languageOptions: {
      globals: {
        ...globals.node,
      },
    },
  },
);
