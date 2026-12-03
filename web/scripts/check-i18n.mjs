// Fails when the UI copy is incomplete (docs/10 §1: every UI string goes through the i18n layer, in
// zh-CN and en). The type of `en` already forces the same keys as `zh-CN`; this also checks
//   1. both locales have the same keys, none empty, with the same {placeholders};
//   2. a key built at run time (t(`issues.${rule}`)) starts with a prefix that exists;
//   3. no text is written straight into the JSX of Banyan's own components: JSX text, string
//      attributes people read (aria-label, placeholder, title, alt, label, hint, description) and
//      string literals rendered as children.
// BoardUI's copied components are left out; their English goes through lib/i18n/boardui.ts.
//
// Run: pnpm check:i18n
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

import ts from "typescript";

const root = fileURLToPath(new URL("..", import.meta.url));
const SCAN = ["app", "components/banyan", "lib"];
const SKIP = new Set(["lib/i18n", "lib/api-types.ts"]);
const READ_ATTRIBUTES = new Set(["aria-label", "placeholder", "title", "alt", "label", "hint", "description", "tooltip"]);
const LETTERS = /\p{L}/u;
// Not copy: a URL scheme, a separator, a unit.
const ALLOWED = new Set(["https://", "http://"]);

const problems = [];

// --- 1. the messages -----------------------------------------------------------------------------

function loadMessages() {
  const source = readFileSync(join(root, "lib/i18n/messages.ts"), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  const module = { exports: {} };
  new Function("module", "exports", outputText)(module, module.exports);
  return module.exports.MESSAGES;
}

function flatten(node, prefix = "", out = new Map()) {
  for (const [key, value] of Object.entries(node)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") out.set(path, value);
    else flatten(value, path, out);
  }
  return out;
}

// `{{variable}}` in copy is literal example text (a template's syntax), not a placeholder.
const placeholders = (text) =>
  [...text.replace(/\{\{[^}]*\}\}/g, "").matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",");

const messages = loadMessages();
const zh = flatten(messages["zh-CN"]);
const en = flatten(messages.en);
for (const [key, text] of zh) {
  if (!en.has(key)) problems.push(`messages: "${key}" is in zh-CN but not en`);
  else if (placeholders(text) !== placeholders(en.get(key))) {
    problems.push(`messages: "${key}" has {${placeholders(text)}} in zh-CN but {${placeholders(en.get(key))}} in en`);
  }
  if (!text.trim()) problems.push(`messages: "${key}" is empty in zh-CN`);
}
for (const [key, text] of en) {
  if (!zh.has(key)) problems.push(`messages: "${key}" is in en but not zh-CN`);
  if (!text.trim()) problems.push(`messages: "${key}" is empty in en`);
}
const prefixes = new Set([...zh.keys()].flatMap((key) => key.split(".").slice(0, -1).map((_, i, parts) => parts.slice(0, i + 1).join("."))));

// --- 2 and 3. the source -------------------------------------------------------------------------

function* files(dir) {
  for (const entry of readdirSync(join(root, dir), { withFileTypes: true })) {
    const path = `${dir}/${entry.name}`;
    if (SKIP.has(path)) continue;
    if (entry.isDirectory()) yield* files(path);
    else if (/\.tsx?$/.test(entry.name)) yield path;
  }
}

const readable = (text) => LETTERS.test(text) && !ALLOWED.has(text.trim());
// Elements whose content is not copy: inline scripts (next/script too), and key caps (<Kbd>S</Kbd>).
const NOT_COPY = new Set(["script", "Script", "Kbd"]);

function insideNotCopy(node) {
  for (let parent = node.parent; parent; parent = parent.parent) {
    if (ts.isJsxElement(parent) && NOT_COPY.has(parent.openingElement.tagName.getText())) return true;
  }
  return false;
}

function check(path) {
  const source = ts.createSourceFile(path, readFileSync(join(root, path), "utf8"), ts.ScriptTarget.Latest, true);
  const at = (node) => `${path}:${source.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;

  function visit(node) {
    if (ts.isJsxText(node) && readable(node.text.trim()) && !insideNotCopy(node)) {
      problems.push(`${at(node)}: text in JSX: "${node.text.trim().slice(0, 60)}"`);
    }
    if (ts.isJsxAttribute(node) && READ_ATTRIBUTES.has(node.name.getText(source))) {
      const value = node.initializer;
      const literal =
        value && ts.isStringLiteral(value)
          ? value
          : value && ts.isJsxExpression(value) && value.expression && ts.isStringLiteralLike(value.expression)
            ? value.expression
            : null;
      if (literal && readable(literal.text)) {
        problems.push(`${at(node)}: ${node.name.getText(source)}="${literal.text.slice(0, 60)}"`);
      }
    }
    if (
      ts.isJsxExpression(node) &&
      node.expression &&
      ts.isStringLiteralLike(node.expression) &&
      (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent)) &&
      readable(node.expression.text) &&
      !insideNotCopy(node)
    ) {
      problems.push(`${at(node)}: string child in JSX: "${node.expression.text.slice(0, 60)}"`);
    }
    // t(`prefix.${…}`): the part before the first substitution must name a group of messages.
    let key = ts.isCallExpression(node) && node.expression.getText(source) === "t" ? node.arguments[0] : undefined;
    while (key && (ts.isAsExpression(key) || ts.isParenthesizedExpression(key))) key = key.expression;
    if (key && ts.isTemplateExpression(key)) {
      const head = key.head.text;
      const prefix = head.replace(/\.$/, "");
      if (!head.endsWith(".") || !prefixes.has(prefix)) {
        problems.push(`${at(node)}: t(\`${head}…\`) does not start with a message group`);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
}

for (const dir of SCAN) for (const path of files(dir)) check(path);

if (problems.length) {
  console.error(problems.join("\n"));
  console.error(`\n${problems.length} i18n problem(s). Put the text in lib/i18n/messages.ts (zh-CN and en).`);
  process.exit(1);
}
console.log(`i18n: ${zh.size} keys in zh-CN and en, no hard-coded copy in ${SCAN.join(", ")} (${relative(process.cwd(), root) || "."})`);
