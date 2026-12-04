/**
 * Pure calendar range & grid helpers for `/calendar` (docs/05 §6, docs/09 §2).
 * Weeks start on Monday to match `docs/09 §2` and the overview's weekly cadence.
 * Every window returned here is a half-open `[start, end)` local-midnight range well under the
 * backend's 93-day ceiling (at most 42 days in month view).
 */

import { localDayKey } from "./format";
import type { Locale } from "./i18n/messages";

export type CalendarView = "month" | "week" | "list";

export interface CalendarWindow {
  start: Date;
  end: Date;
  startIso: string;
  endIso: string;
  days: Date[];
  focusMonth: number;
  focusYear: number;
}

export function startOfDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

export function addDays(date: Date, days: number): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);
}

export function parseDayKey(dayKey: string): Date {
  const [y, m, d] = dayKey.split("-").map(Number);
  return new Date(y, m - 1, d);
}

/** Local midnight of the Monday on or before `date`. */
export function startOfMondayWeek(date: Date): Date {
  const day = startOfDay(date);
  const diff = (day.getDay() + 6) % 7;
  return addDays(day, -diff);
}

/** Half-open `[start, end)` window and every local day covered by `view` around `anchor`. */
export function getCalendarWindow(view: CalendarView, anchor: Date): CalendarWindow {
  const focusYear = anchor.getFullYear();
  const focusMonth = anchor.getMonth();
  let start: Date;
  let end: Date;

  if (view === "week") {
    start = startOfMondayWeek(anchor);
    end = addDays(start, 7);
  } else if (view === "list") {
    start = new Date(focusYear, focusMonth, 1);
    end = new Date(focusYear, focusMonth + 1, 1);
  } else {
    const first = new Date(focusYear, focusMonth, 1);
    const last = new Date(focusYear, focusMonth + 1, 0);
    start = startOfMondayWeek(first);
    end = addDays(startOfMondayWeek(last), 7);
  }

  const days: Date[] = [];
  for (let cursor = start; cursor < end; cursor = addDays(cursor, 1)) {
    days.push(cursor);
  }

  return {
    start,
    end,
    startIso: start.toISOString(),
    endIso: end.toISOString(),
    days,
    focusMonth,
    focusYear,
  };
}

/** Step backward or forward by one month (for month/list views) or one week (for week view). */
export function shiftAnchor(view: CalendarView, anchor: Date, delta: -1 | 1): Date {
  if (view === "week") return addDays(startOfDay(anchor), delta * 7);
  return new Date(anchor.getFullYear(), anchor.getMonth() + delta, 1);
}

/** Seven short weekday labels starting on Monday (e.g. 周一..周日 / Mon..Sun). */
export function weekdayLabels(locale: Locale): string[] {
  const formatter = new Intl.DateTimeFormat(locale, { weekday: "short" });
  // 2024-01-01 is a Monday.
  return Array.from({ length: 7 }, (_, i) => formatter.format(new Date(2024, 0, 1 + i)));
}

/** Heading for the currently displayed period (month name or week span). */
export function formatPeriodTitle(view: CalendarView, anchor: Date, days: readonly Date[], locale: Locale): string {
  if (view === "week" && days.length > 0) {
    const first = days[0];
    const last = days[days.length - 1];
    const sameYear = first.getFullYear() === last.getFullYear();
    const firstStr = first.toLocaleDateString(locale, {
      year: sameYear ? undefined : "numeric",
      month: "short",
      day: "numeric",
    });
    const lastStr = last.toLocaleDateString(locale, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
    return `${firstStr} – ${lastStr}`;
  }
  return anchor.toLocaleDateString(locale, { year: "numeric", month: "long" });
}

/** Full weekday + date heading for a day breakdown card (e.g. `12月5日 周六`). */
export function formatDayHeading(dayKey: string, locale: Locale): string {
  const date = parseDayKey(dayKey);
  return date.toLocaleDateString(locale, {
    year: "numeric",
    month: "short",
    day: "numeric",
    weekday: "short",
  });
}

/** Pick the default selected day in a window: today if inside the window, else the first day of the focus month. */
export function defaultSelectedDay(window: CalendarWindow, todayKey: string): string {
  if (window.days.some((d) => localDayKey(d) === todayKey)) return todayKey;
  const firstInFocus = window.days.find((d) => d.getMonth() === window.focusMonth);
  return localDayKey(firstInFocus ?? window.start);
}
