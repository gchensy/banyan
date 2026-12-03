import type { Locale } from "./i18n/messages";

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return "";
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) {
    const mb = bytes / 1024 ** 2;
    return `${mb >= 10 ? Math.round(mb) : mb.toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** 75 → "1:15", 3725 → "1:02:05". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  const pad = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

function gcd(a: number, b: number): number {
  return b ? gcd(b, a % b) : a;
}

/** 1080×1440 → "3:4"; sizes that don't reduce to small numbers are shown as a decimal. */
export function aspectLabel(width: number | null | undefined, height: number | null | undefined): string {
  if (!width || !height) return "";
  const d = gcd(width, height);
  const [w, h] = [width / d, height / d];
  return w <= 32 && h <= 32 ? `${w}:${h}` : `${(width / height).toFixed(2)}:1`;
}

export function formatDate(iso: string, locale: Locale): string {
  return new Date(iso).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" });
}

/** A `date` (YYYY-MM-DD, no time zone) as the reader's calendar day. */
export function formatDay(day: string, locale: Locale): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" });
}

/** Whole days from today until a YYYY-MM-DD date, in the reader's time zone; negative once past. */
export function daysUntil(day: string): number {
  const [y, m, d] = day.split("-").map(Number);
  const today = new Date();
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((new Date(y, m - 1, d).getTime() - start.getTime()) / 86_400_000);
}

/** Tags as people type them: comma-separated, Chinese or ASCII commas, `#` optional (docs/07 §4). */
export function parseTags(text: string): string[] {
  const seen = new Set<string>();
  const tags: string[] = [];
  for (const raw of text.split(/[,，]/)) {
    const tag = raw.trim().replace(/^#+/, "").trim();
    if (tag && !seen.has(tag.toLowerCase())) {
      seen.add(tag.toLowerCase());
      tags.push(tag);
    }
  }
  return tags;
}

/** An instant as the reader's local date and time, to the minute. */
export function formatDateTime(iso: string, locale: Locale): string {
  return new Date(iso).toLocaleString(locale, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** "3 min ago", "yesterday", or the date once it is more than a week old. */
export function formatRelative(iso: string, locale: Locale, now = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000);
  const abs = Math.abs(seconds);
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  if (abs < 60) return rtf.format(0, "second");
  if (abs < 3600) return rtf.format(Math.round(seconds / 60), "minute");
  if (abs < 86_400) return rtf.format(Math.round(seconds / 3600), "hour");
  if (abs < 7 * 86_400) return rtf.format(Math.round(seconds / 86_400), "day");
  return formatDate(iso, locale);
}

/** A Date as the value of `<input type="datetime-local">`: the reader's local time, to the minute. */
export function toLocalInput(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** The ISO instant of a `datetime-local` value, or null when it is empty or not a date. */
export function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

/**
 * The calendar day of an instant that is a midnight in the server's time zone (`BANYAN_TIMEZONE`),
 * such as the start of a week in the overview. The browser does not know that zone, but a midnight
 * gives it away: the UTC time of day is the offset. Formatting in the reader's own zone instead would
 * show Sunday for a Monday whenever the two zones are far apart.
 */
export function formatServerDay(iso: string, locale: Locale, withYear = true): string {
  const at = new Date(iso);
  const minutes = at.getUTCHours() * 60 + at.getUTCMinutes();
  const offset = minutes === 0 ? 0 : minutes <= 12 * 60 ? -minutes : 24 * 60 - minutes;
  return new Date(at.getTime() + offset * 60_000).toLocaleDateString(locale, {
    timeZone: "UTC",
    ...(withYear ? { year: "numeric" } : {}),
    month: "short",
    day: "numeric",
  });
}
