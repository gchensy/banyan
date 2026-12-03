"use client";

import { RiExternalLinkLine, RiTrophyLine } from "@remixicon/react";
import { useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { platformName, usePerformance, usePlatforms, type PerformanceWindow } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { ErrorState, Skeleton } from "../ui/states";
import { formatCount, formatRate, METRIC_FIELDS, WINDOW_LABEL } from "./numbers";

const WINDOWS: readonly PerformanceWindow[] = ["d7", "d1", "d30", "latest"];
const RATES = ["er", "like_rate", "comment_rate", "save_rate"] as const;

/**
 * One content across its platforms (docs/06 §4.1): one row per published post, counts as read and the
 * rates that can be compared between platforms. D+7 by default; the best post per rate is marked
 * once at least two have a number. Raw counts are never added up across platforms.
 */
export function ContentPerformance({ contentId, className }: { contentId: string; className?: string }) {
  const { t, locale } = useI18n();
  const [window, setWindow] = useState<PerformanceWindow>("d7");
  const performance = usePerformance(contentId, window);
  const platforms = usePlatforms();

  return (
    <Panel
      className={className}
      title={
        <span className="flex flex-wrap items-center justify-between gap-2">
          {t("performance.title")}
          <SegmentedControl
            aria-label={t("performance.window")}
            selectedKeys={[window]}
            onSelectionChange={(keys) => {
              const [key] = [...keys];
              if (key) setWindow(key as PerformanceWindow);
            }}
          >
            {WINDOWS.map((w) => (
              <SegmentedControlItem key={w} id={w}>
                {w === "latest" ? t("performance.latest") : t(WINDOW_LABEL[w])}
              </SegmentedControlItem>
            ))}
          </SegmentedControl>
        </span>
      }
    >
      {performance.isPending ? (
        <Skeleton className="h-32" />
      ) : performance.isError ? (
        <ErrorState error={performance.error} onRetry={() => void performance.refetch()} />
      ) : performance.data.rows.length === 0 ? (
        <p className="text-body-2-regular text-text-tertiary">{t("performance.empty")}</p>
      ) : (
        <div className={cx("overflow-x-auto", performance.isPlaceholderData && "opacity-60")}>
          <table className="w-full min-w-[760px] text-body-2-regular">
            <thead>
              <tr className="text-caption-1-medium text-text-tertiary">
                <th className="py-1.5 pe-3 text-start font-medium">{t("performance.post")}</th>
                {METRIC_FIELDS.map((name) => (
                  <th key={name} className="px-2 py-1.5 text-end font-medium">
                    {t(`metrics.field.${name}`)}
                  </th>
                ))}
                {RATES.map((rate) => (
                  <th key={rate} className="px-2 py-1.5 text-end font-medium">
                    {t(`performance.rate.${rate}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {performance.data.rows.map((row) => {
                const platform = platforms.data?.find((p) => p.code === row.platform_code);
                const m = row.metrics;
                return (
                  <tr key={row.target_id} className="border-t border-separator-border align-top text-text-primary">
                    <td className="py-2 pe-3">
                      <span className="flex items-start gap-2">
                        <PlatformMark code={row.platform_code} platform={platform} size="sm" />
                        <span className="flex min-w-0 flex-col">
                          <span className="flex items-center gap-1.5">
                            {platformName(platform, row.platform_code, locale)}
                            {row.post_url && (
                              <a
                                href={row.post_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                aria-label={t("publish.target.openPost")}
                                className="text-foreground-icon-tertiary hover:text-text-primary"
                              >
                                <RiExternalLinkLine className="size-3.5" aria-hidden />
                              </a>
                            )}
                          </span>
                          <span className="text-caption-1-regular text-text-tertiary">
                            {row.account_name} · {formatDate(row.published_at, locale)}
                          </span>
                          <span className="text-caption-1-regular text-text-tertiary">
                            {m
                              ? `${t(WINDOW_LABEL[m.window_kind])} · ${t("performance.readings", { count: row.snapshots })}`
                              : t("performance.noReading")}
                            {m?.partial && ` · ${t("performance.partial")}`}
                          </span>
                        </span>
                      </span>
                    </td>
                    {METRIC_FIELDS.map((name) => (
                      <td key={name} className="px-2 py-2 text-end tabular-nums">
                        {formatCount(m?.[name], locale)}
                      </td>
                    ))}
                    {RATES.map((rate) => {
                      const best = performance.data.best[rate] === row.target_id;
                      return (
                        <td key={rate} className="px-2 py-2 text-end tabular-nums">
                          {best ? (
                            <Chip variant="caption" color="lime" className="gap-1" title={t("performance.best")}>
                              <RiTrophyLine className="size-3" aria-hidden />
                              {formatRate(m?.[rate])}
                              <span className="sr-only">{t("performance.best")}</span>
                            </Chip>
                          ) : (
                            formatRate(m?.[rate])
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2 text-caption-1-regular text-text-tertiary">{t("performance.note")}</p>
        </div>
      )}
    </Panel>
  );
}
