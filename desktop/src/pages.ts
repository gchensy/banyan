// The two pages the shell shows itself, before the UI is there: "starting" and the diagnostics page
// (docs/13 §4.2). Plain HTML in a data: URL, no script. Their buttons are links to `banyan-action:`,
// which the window intercepts (window.ts) only while one of these pages is showing.
import { htmlLang, t } from "./strings";

export const ACTION_SCHEME = "banyan-action:";
export type Action = "retry" | "logs" | "quit";

function escape(text: string): string {
  return text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

function page(body: string): string {
  const html = `<!doctype html>
<html lang="${htmlLang()}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Banyan</title>
<style>
  :root { color-scheme: light dark; --fg: #18181b; --muted: #71717a; --bg: #ffffff; --line: #e4e4e7; --accent: #1447e6; }
  @media (prefers-color-scheme: dark) { :root { --fg: #fafafa; --muted: #a1a1aa; --bg: #0b0b0c; --line: #27272a; --accent: #6b9bff; } }
  html, body { height: 100%; margin: 0; }
  body { display: flex; align-items: center; justify-content: center; background: var(--bg); color: var(--fg);
         font: 14px/1.6 system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
  main { max-width: 520px; padding: 32px; }
  h1 { font-size: 20px; margin: 0 0 8px; font-weight: 600; }
  p { margin: 0 0 12px; color: var(--muted); }
  .reason { color: var(--fg); }
  code { font: 12px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; word-break: break-all; }
  .actions { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 20px; }
  a.button { padding: 8px 14px; border: 1px solid var(--line); border-radius: 8px; color: var(--fg); text-decoration: none; }
  a.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--accent);
         margin-right: 8px; animation: pulse 1.4s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: .25; } }
  @media (prefers-reduced-motion: reduce) { .dot { animation: none; } }
</style>
</head>
<body><main>${body}</main></body>
</html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

export function startingPage(): string {
  const s = t();
  return page(`<h1><span class="dot"></span>${escape(s.startingTitle)}</h1><p>${escape(s.startingBody)}</p>`);
}

export function diagnosticsPage(reason: string, logFile: string): string {
  const s = t();
  return page(`<h1>${escape(s.failedTitle)}</h1>
<p class="reason">${escape(reason)}</p>
<p>${escape(s.logFile)}: <code>${escape(logFile)}</code></p>
<div class="actions">
  <a class="button primary" href="${ACTION_SCHEME}retry">${escape(s.retry)}</a>
  <a class="button" href="${ACTION_SCHEME}logs">${escape(s.openLogs)}</a>
  <a class="button" href="${ACTION_SCHEME}quit">${escape(s.quit)}</a>
</div>`);
}

export function isShellPage(url: string): boolean {
  return url.startsWith("data:");
}
