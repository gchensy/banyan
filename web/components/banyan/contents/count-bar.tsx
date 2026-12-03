"use client";

import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

/**
 * How full a field is against the platform's limit: a bar plus `count / max`. Amber from 90%, rose
 * over the limit; a recommended range (Zhihu's 1500–4000) is drawn as a band. Without a limit only
 * the count shows.
 */
export function CountBar({
  count,
  max,
  recommended,
  label,
  compact = false,
}: {
  count: number;
  max: number | null;
  recommended?: [number, number] | null;
  label: string;
  compact?: boolean;
}) {
  const { t } = useI18n();
  // Without a hard limit the scale runs to a bit past the recommended range, so the band is visible.
  const scale = max ?? (recommended ? Math.round(recommended[1] * 1.25) : null);
  const over = max !== null && count > max;
  const near = max !== null && !over && count >= max * 0.9;
  const fill = scale ? Math.min(1, count / scale) : 0;
  const tone = over ? "bg-status-rose-text" : near ? "bg-status-yellow-text" : "bg-accent-500";
  const text =
    max !== null ? t("editor.count.ofMax", { count, max }) : t("editor.count.only", { count });
  return (
    <div className={cx("flex items-center gap-2", compact ? "min-w-0" : "w-full")}>
      {scale !== null && (
        <div
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={scale}
          aria-valuenow={Math.min(count, scale)}
          aria-valuetext={text}
          className={cx("relative h-1.5 flex-1 overflow-hidden rounded-full bg-background-tertiary-default", compact && "min-w-8")}
        >
          {recommended && (
            <span
              aria-hidden
              className="absolute inset-y-0 bg-status-lime-background"
              style={{
                insetInlineStart: `${(recommended[0] / scale) * 100}%`,
                width: `${((Math.min(recommended[1], scale) - recommended[0]) / scale) * 100}%`,
              }}
            />
          )}
          <span
            aria-hidden
            className={cx("absolute inset-y-0 start-0 rounded-full transition-[width] duration-150", tone)}
            style={{ width: `${fill * 100}%` }}
          />
        </div>
      )}
      {!compact && (
        <span
          className={cx(
            "shrink-0 text-caption-1-medium tabular-nums",
            over ? "text-text-error-primary" : "text-text-tertiary",
          )}
        >
          {text}
        </span>
      )}
    </div>
  );
}
