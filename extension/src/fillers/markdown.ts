import { Marked, type Tokens } from "marked";

const SAFE_URL_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

function escapeHtml(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function sanitizeUrl(href: string | null | undefined): string | null {
  if (!href) return null;
  const trimmed = href.trim();
  if (!trimmed) return null;
  // Allow relative paths and fragments, rejecting protocol-relative URLs (//host or /\host).
  if (
    (trimmed.startsWith("/") && !trimmed.startsWith("//") && !trimmed.startsWith("/\\")) ||
    trimmed.startsWith("#") ||
    trimmed.startsWith("./") ||
    trimmed.startsWith("../")
  ) {
    return trimmed;
  }
  try {
    const parsed = new URL(trimmed);
    return SAFE_URL_PROTOCOLS.has(parsed.protocol) ? parsed.href : null;
  } catch {
    return null;
  }
}

function createSafeMarked(): Marked {
  const instance = new Marked({
    gfm: true,
    breaks: false,
    async: false,
  });

  instance.use({
    renderer: {
      // Escape raw HTML embedded in Markdown so untrusted tags/scripts are never injected into editors.
      html({ text }: Tokens.HTML | Tokens.Tag): string {
        return escapeHtml(text);
      },
      link(token: Tokens.Link): string {
        const inner = this.parser.parseInline(token.tokens);
        const safeHref = sanitizeUrl(token.href);
        if (!safeHref) {
          return inner;
        }
        const titleAttr = token.title ? ` title="${escapeHtml(token.title)}"` : "";
        return `<a href="${escapeHtml(safeHref)}"${titleAttr}>${inner}</a>`;
      },
      image(token: Tokens.Image): string {
        const safeSrc = sanitizeUrl(token.href);
        const alt = escapeHtml(token.text ?? "");
        if (!safeSrc) {
          return alt;
        }
        const titleAttr = token.title ? ` title="${escapeHtml(token.title)}"` : "";
        return `<img src="${escapeHtml(safeSrc)}" alt="${alt}"${titleAttr} />`;
      },
    },
  });

  return instance;
}

const safeMarked = createSafeMarked();

/**
 * Converts Markdown to clean, sanitized HTML suitable for pasting into rich-text
 * editors such as TipTap / ProseMirror (Bilibili article, docs/05 §5.2).
 *
 * Preserves headings, bold/italic/strikethrough, links, ordered/unordered lists,
 * blockquotes, horizontal rules, inline code, and fenced code blocks, while
 * neutralizing raw HTML and unsafe URL schemes (e.g. javascript:).
 */
export function markdownToHtml(markdown: string): string {
  if (!markdown) return "";
  const rendered = safeMarked.parse(markdown, { async: false });
  return typeof rendered === "string" ? rendered.trim() : "";
}
