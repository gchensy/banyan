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
export function formatDay(day: string, locale: Locale, withYear = true): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(locale, {
    ...(withYear ? { year: "numeric" } : {}),
    month: "short",
    day: "numeric",
  });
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

/** Local time of day (`HH:mm`) for an ISO instant. */
export function formatTime(iso: string, locale: Locale): string {
  return new Date(iso).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
}

/** The browser's IANA time zone name, e.g. `Asia/Shanghai`. */
export function localTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

/** Human-readable local time zone with UTC offset, e.g. `Asia/Shanghai (UTC+8)`. */
export function localTimeZoneLabel(now = new Date()): string {
  const tz = localTimeZone();
  const offsetMin = -now.getTimezoneOffset();
  if (tz === "UTC" && offsetMin === 0) return "UTC";
  const sign = offsetMin >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMin);
  const hours = Math.floor(abs / 60);
  const mins = abs % 60;
  const utc = mins ? `UTC${sign}${hours}:${String(mins).padStart(2, "0")}` : `UTC${sign}${hours}`;
  return `${tz} (${utc})`;
}

/** `YYYY-MM-DD` for a local Date. */
export function localDayKey(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** `YYYY-MM-DD` of an ISO instant in the reader's local time zone. */
export function isoToLocalDayKey(iso: string): string {
  return localDayKey(new Date(iso));
}

/** True when an ISO timestamp is valid and strictly in the future. */
export function isFutureIso(iso: string | null, now = Date.now()): boolean {
  if (!iso) return false;
  const ms = new Date(iso).getTime();
  return !Number.isNaN(ms) && ms > now;
}

/**
 * Move an ISO timestamp onto another local calendar day (`YYYY-MM-DD`) while keeping its original
 * local clock time (hours & minutes). Used when dragging a scheduled target to another day.
 */
export function combineDayWithTimeFromIso(dayKey: string, originalIso: string | null, fallbackHour = 9): string {
  const [y, m, d] = dayKey.split("-").map(Number);
  const ref = originalIso ? new Date(originalIso) : null;
  const validRef = ref && !Number.isNaN(ref.getTime()) ? ref : null;
  const hours = validRef ? validRef.getHours() : fallbackHour;
  const minutes = validRef ? validRef.getMinutes() : 0;
  return new Date(y, m - 1, d, hours, minutes, 0, 0).toISOString();
}
