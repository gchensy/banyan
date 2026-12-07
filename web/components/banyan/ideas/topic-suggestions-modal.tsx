"use client";

import {
  RiArrowRightUpLine,
  RiCheckboxCircleLine,
  RiEyeLine,
  RiLightbulbLine,
  RiMagicLine,
} from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { api, errorMessage } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  keys,
  platformName,
  usePlatforms,
  type PerformanceWindow,
  type Platform,
  type SuggestedTopicOut,
  type TopicSuggestOut,
} from "@/lib/queries";

import { formatRate, WINDOW_LABEL } from "../analytics/numbers";
import { appLink } from "../link";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { ScoreChip } from "./labels";

const WINDOWS: readonly PerformanceWindow[] = ["d7", "d1", "d30", "latest"];

/**
 * Rule-based topic suggestions modal (`POST /api/v1/ideas/suggest`, docs/06 §5).
 * Supports `dry_run: true` preview before writing to the ideas inbox, or direct creation.
 */
export function TopicSuggestionsModal({
  isOpen,
  onClose,
  showIdeasLink = false,
}: {
  isOpen: boolean;
  onClose: () => void;
  /** True when opened outside `/ideas` (e.g. from `/analytics/history`) so the user can jump to the board. */
  showIdeasLink?: boolean;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const platforms = usePlatforms();

  const [windowKind, setWindowKind] = useState<PerformanceWindow>("d7");
  const [lookbackText, setLookbackText] = useState("60");
  const [limitText, setLimitText] = useState("5");
  const [busyMode, setBusyMode] = useState<"preview" | "create" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{ mode: "preview" | "created"; data: TopicSuggestOut } | null>(null);

  const lookbackNum = Number(lookbackText);
  const limitNum = Number(limitText);
  const lookbackInvalid = !Number.isInteger(lookbackNum) || lookbackNum < 1 || lookbackNum > 365;
  const limitInvalid = !Number.isInteger(limitNum) || limitNum < 1 || limitNum > 20;
  const formInvalid = lookbackInvalid || limitInvalid;

  async function runSuggest(dryRun: boolean) {
    if (formInvalid) {
      setError(lookbackInvalid ? t("errors.INVALID_LOOKBACK") : t("errors.INVALID_LIMIT"));
      return;
    }
    setError(null);
    setBusyMode(dryRun ? "preview" : "create");
    try {
      const data = await api<TopicSuggestOut>("/ideas/suggest", {
        method: "POST",
        body: {
          limit: limitNum,
          lookback_days: lookbackNum,
          window: windowKind,
          dry_run: dryRun,
        },
      });
      setResult({ mode: dryRun ? "preview" : "created", data });
      if (!dryRun) {
        void client.invalidateQueries({ queryKey: keys.ideasAll });
        void client.invalidateQueries({ queryKey: keys.overview });
        if (data.created.length > 0) {
          notify(t("topicSuggestions.createdNotice", { count: data.created.length }), "success");
        } else {
          notify(t("topicSuggestions.noneCreatedNotice"), "info");
        }
      }
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusyMode(null);
    }
  }

  const platformList = platforms.data ?? [];

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      size="wide"
      title={t("topicSuggestions.title")}
      description={t("topicSuggestions.description")}
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-3 rounded-2xl bg-background-secondary-default p-3.5">
          <div className="flex flex-col gap-1">
            <span className="text-body-2-medium text-text-primary">{t("topicSuggestions.windowLabel")}</span>
            <SegmentedControl
              aria-label={t("topicSuggestions.windowLabel")}
              selectedKeys={[windowKind]}
              onSelectionChange={(keys) => {
                const [next] = [...keys];
                if (next) setWindowKind(next as PerformanceWindow);
              }}
            >
              {WINDOWS.map((w) => (
                <SegmentedControlItem key={w} id={w}>
                  {w === "latest" ? t("performance.latest") : t(WINDOW_LABEL[w])}
                </SegmentedControlItem>
              ))}
            </SegmentedControl>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              size="small"
              type="number"
              label={t("topicSuggestions.lookbackLabel")}
              hint={lookbackInvalid ? t("errors.INVALID_LOOKBACK") : t("topicSuggestions.lookbackHint")}
              isInvalid={lookbackInvalid}
              value={lookbackText}
              onChange={setLookbackText}
            />
            <Input
              size="small"
              type="number"
              label={t("topicSuggestions.limitLabel")}
              hint={limitInvalid ? t("errors.INVALID_LIMIT") : t("topicSuggestions.limitHint")}
              isInvalid={limitInvalid}
              value={limitText}
              onChange={setLimitText}
            />
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiEyeLine}
              disabled={busyMode !== null || formInvalid}
              onClick={() => void runSuggest(true)}
            >
              {busyMode === "preview" ? t("topicSuggestions.previewing") : t("topicSuggestions.preview")}
            </Button>
            <Button
              size="small"
              leadingIcon={RiMagicLine}
              disabled={busyMode !== null || formInvalid}
              onClick={() => void runSuggest(false)}
            >
              {busyMode === "create" ? t("topicSuggestions.creating") : t("topicSuggestions.create")}
            </Button>
          </div>
        </div>

        <FormError message={error} />

        {result && (
          <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-caption-1-regular text-text-secondary">
              <div className="flex flex-wrap items-center gap-2">
                <Chip variant="caption" color={result.mode === "created" ? "lime" : "blue"}>
                  {t(result.mode === "created" ? "topicSuggestions.badgeCreated" : "topicSuggestions.badgePreview")}
                </Chip>
                <span className="tabular-nums">
                  {t("topicSuggestions.baselineLabel", {
                    er: formatRate(result.data.baseline_median_er),
                    days: result.data.lookback_days,
                  })}
                </span>
              </div>
              {result.mode === "created" && result.data.created.length > 0 && showIdeasLink && (
                <ButtonLink
                  size="xs"
                  variant="secondary"
                  trailingIcon={RiArrowRightUpLine}
                  {...appLink("/ideas")}
                >
                  {t("topicSuggestions.openIdeas")}
                </ButtonLink>
              )}
            </div>

            {result.data.baseline_median_er === null ? (
              <div className="flex flex-col items-center gap-1.5 rounded-2xl bg-background-secondary-default px-4 py-6 text-center">
                <RiLightbulbLine className="size-6 text-foreground-icon-tertiary" aria-hidden />
                <p className="text-body-2-semibold text-text-primary">{t("topicSuggestions.noBaselineTitle")}</p>
                <p className="max-w-md text-caption-1-regular text-text-tertiary">
                  {t("topicSuggestions.noBaselineBody")}
                </p>
              </div>
            ) : result.data.created.length === 0 ? (
              <div className="flex flex-col items-center gap-1.5 rounded-2xl bg-background-secondary-default px-4 py-6 text-center">
                <RiCheckboxCircleLine className="size-6 text-foreground-icon-tertiary" aria-hidden />
                <p className="text-body-2-semibold text-text-primary">{t("topicSuggestions.emptyTitle")}</p>
                <p className="max-w-md text-caption-1-regular text-text-tertiary">
                  {t("topicSuggestions.emptyBody", { days: result.data.lookback_days })}
                </p>
              </div>
            ) : (
              <ul className="flex flex-col gap-2.5">
                {result.data.created.map((cand) => (
                  <CandidateCard
                    key={cand.topic}
                    candidate={cand}
                    platforms={platformList}
                    created={result.mode === "created"}
                    locale={locale}
                  />
                ))}
              </ul>
            )}

            {result.data.skipped.length > 0 && (
              <div className="flex flex-col gap-1.5 rounded-xl bg-background-secondary-default p-3">
                <span className="text-caption-1-semibold text-text-secondary">
                  {t("topicSuggestions.skippedHeading", { count: result.data.skipped.length })}
                </span>
                <ul className="flex flex-wrap gap-1.5">
                  {result.data.skipped.map((item) => (
                    <li key={`${item.topic}-${item.reason}`}>
                      <Chip variant="caption" color="soft">
                        #{item.topic} · {t(`topicSuggestions.skipReason.${item.reason}`)}
                      </Chip>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}

function CandidateCard({
  candidate,
  platforms,
  created,
  locale,
}: {
  candidate: SuggestedTopicOut;
  platforms: readonly Platform[];
  created: boolean;
  locale: "zh-CN" | "en";
}) {
  const { t } = useI18n();
  const bestPlat = candidate.best_platform
    ? platforms.find((p) => p.code === candidate.best_platform)
    : undefined;

  return (
    <li className="flex flex-col gap-2 rounded-2xl border border-separator-border bg-background-primary-default p-3.5 dark:bg-background-tertiary-default">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
          <span className="text-body-2-semibold text-text-primary">{candidate.title}</span>
          <Chip variant="caption" color="soft">
            #{candidate.topic}
          </Chip>
          {created && candidate.idea && (
            <Chip variant="caption" color="lime">
              {t("topicSuggestions.addedToInbox")}
            </Chip>
          )}
        </div>
        <ScoreChip score={candidate.score} />
      </div>

      <p className="text-caption-1-regular text-text-secondary">{candidate.reason}</p>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-regular text-text-tertiary tabular-nums">
        <span>
          {t("topicSuggestions.candidateStats", {
            er: formatRate(candidate.median_er),
            lift: candidate.er_lift.toFixed(2),
            contents: candidate.content_count,
            days: candidate.days_since_last_published,
            last: formatDate(candidate.last_published_at, locale),
          })}
        </span>
        {candidate.best_platform && (
          <span className="inline-flex items-center gap-1">
            <PlatformMark
              code={candidate.best_platform}
              platform={bestPlat}
              size="sm"
              className="size-4 border-0 bg-transparent"
            />
            <span>{platformName(bestPlat, candidate.best_platform, locale)}</span>
          </span>
        )}
      </div>

      {candidate.matched_accounts.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          {candidate.matched_accounts.map((acc) => {
            const plat = platforms.find((p) => p.code === acc.platform_code);
            const reasonLabels = acc.match_reasons.map((r) => t(`topicSuggestions.matchReason.${r}`)).join(" + ");
            return (
              <Chip key={acc.account_id} variant="caption" color="blue">
                {acc.display_name} ({platformName(plat, acc.platform_code, locale)} · {reasonLabels})
              </Chip>
            );
          })}
        </div>
      )}
    </li>
  );
}
