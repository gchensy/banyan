"use client";

import {
  RiAddLine,
  RiAlertLine,
  RiArrowRightSLine,
  RiBarChartBoxLine,
  RiCheckboxCircleLine,
  RiDownload2Line,
  RiExternalLinkLine,
  RiLightbulbLine,
} from "@remixicon/react";
import type { ReactNode } from "react";

import { Chip } from "@/components/base/badges/chip";
import { ButtonLink } from "@/components/base/buttons/button";
import { API_BASE, type Schemas } from "@/lib/api";
import { formatDate, formatDateTime, formatDay, formatRelative } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { platformName, useOverview, usePlatforms, useTopIdeas, type Platform, type PostMetrics } from "@/lib/queries";
import { cx } from "@/utils/cx";
import { directionalIconClass } from "@/utils/directional-icon";

import { formatCount, formatRate, WINDOW_LABEL } from "../analytics/numbers";
import { OverviewSeriesPanel } from "../analytics/topic-series";
import { ScoreChip } from "../ideas/labels";
import { AppLink, appLink } from "../link";
import { PageHeader, Panel } from "../page";
import { PlatformMark } from "../platform-mark";
import { targetErrorText } from "../publish/errors";
import { ErrorState, Skeleton } from "../ui/states";

type TargetTodo = Schemas["TargetTodo"];
type DueMetrics = Schemas["DueMetrics"];

const ROW =
  "flex w-full items-center gap-3 rounded-lg px-2 py-2 text-start outline-none hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring";

/** `/`: insight cards, this week's posts and what is waiting for a person (docs/06 §5, docs/10 §4). */
export function OverviewScreen() {
  const { t } = useI18n();
  const overview = useOverview();
  const platforms = usePlatforms();
  const actions = (
    <>
      <a
        href={`${API_BASE}/analytics/export.csv`}
        download
        className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-button-default bg-background-primary-default px-2 text-body-medium text-text-primary shadow-xs outline-none hover:bg-background-primary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
      >
        <RiDownload2Line className="size-[18px]" aria-hidden />
        {t("overview.exportCsv")}
      </a>
      <ButtonLink size="small" leadingIcon={RiAddLine} {...appLink("/contents")}>
        {t("nav.contents")}
      </ButtonLink>
    </>
  );

  if (overview.isPending) {
    return (
      <>
        <PageHeader title={t("overview.title")} subtitle={t("overview.subtitle")} actions={actions} />
        <Skeleton className="h-[200px]" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-[220px]" />
          <Skeleton className="h-[220px]" />
          <Skeleton className="h-[220px]" />
        </div>
      </>
    );
  }
  if (overview.isError) {
    return (
      <>
        <PageHeader title={t("overview.title")} subtitle={t("overview.subtitle")} actions={actions} />
        <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />
      </>
    );
  }

  const data = overview.data;
  const list = platforms.data ?? [];
  return (
    <>
      <PageHeader title={t("overview.title")} subtitle={t("overview.subtitle")} actions={actions} />
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <TodoPanel todo={data.todo} platforms={list} />
        <NextIdeasPanel />
      </div>
      <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-4">
        <RankPanel title={t("overview.top")} posts={data.cards.top} platforms={list} empty={t("overview.rankEmpty")} />
        <RankPanel
          title={t("overview.bottom")}
          posts={data.cards.bottom}
          platforms={list}
          empty={data.cards.top.length ? t("overview.bottomEmpty") : t("overview.rankEmpty")}
        />
        <BestPlatformPanel best={data.cards.best_platform} platforms={list} />
        <CadencePanel cadence={data.cards.cadence} due={data.cards.metrics_due} missed={data.cards.metrics_missed} />
      </div>
      {data.cards.ranked_posts > 0 && (
        <p className="-mt-2 px-1 text-caption-1-regular text-text-tertiary">
          {t("overview.rankedNote", { count: data.cards.ranked_posts })}
        </p>
      )}
      <OverviewSeriesPanel series={data.cards.series ?? []} platforms={list} />
      <ThisWeekPanel posts={data.this_week} weekStart={data.week_start_date} platforms={list} />
    </>
  );
}

function PostMark({ code, platforms }: { code: string; platforms: Platform[] }) {
  return <PlatformMark code={code} platform={platforms.find((p) => p.code === code)} size="sm" />;
}

/** A target on its job's page, highlighted, with its numbers open when it is published. */
function TargetLink({ targetId, jobId, children }: { targetId: string; jobId: string; children: ReactNode }) {
  return (
    <AppLink href={`/publish/${jobId}?target=${targetId}`} className={ROW}>
      {children}
    </AppLink>
  );
}

const TODO_GROUPS: { key: "confirm" | "publish_manually" | "check_outcome" | "failed"; label: MessageKey; tone: string }[] = [
  { key: "check_outcome", label: "overview.todo.check_outcome", tone: "text-status-orange-text" },
  { key: "confirm", label: "overview.todo.confirm", tone: "text-status-blue-text" },
  { key: "publish_manually", label: "overview.todo.publish_manually", tone: "text-status-yellow-text" },
  { key: "failed", label: "overview.todo.failed", tone: "text-status-rose-text" },
];

function TodoPanel({ todo, platforms }: { todo: Schemas["Todo"]; platforms: Platform[] }) {
  const { t, locale } = useI18n();
  const total =
    todo.confirm.length +
    todo.publish_manually.length +
    todo.check_outcome.length +
    todo.failed.length +
    todo.accounts.length +
    todo.metrics_due.length +
    todo.metrics_missed.length;

  const targetRow = (item: TargetTodo) => (
    <li key={item.target_id}>
      <TargetLink targetId={item.target_id} jobId={item.job_id}>
        <PostMark code={item.platform_code} platforms={platforms} />
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-body-2-medium text-text-primary">{item.content_title || t("contents.untitled")}</span>
          <span className="truncate text-caption-1-regular text-text-tertiary">
            {platformName(platforms.find((p) => p.code === item.platform_code), item.platform_code, locale)} · {item.account_name} ·{" "}
            {formatRelative(item.updated_at, locale)}
            {targetErrorText(item, t) ? ` · ${targetErrorText(item, t)}` : ""}
          </span>
        </span>
        <RiArrowRightSLine className={cx("size-4 shrink-0 text-foreground-icon-tertiary", directionalIconClass(RiArrowRightSLine))} aria-hidden />
      </TargetLink>
    </li>
  );

  const dueRow = (item: DueMetrics, missed: boolean) => (
    <li key={`${item.target_id}-${item.window_kind}`}>
      <TargetLink targetId={item.target_id} jobId={item.job_id}>
        <PostMark code={item.platform_code} platforms={platforms} />
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-body-2-medium text-text-primary">{item.content_title || t("contents.untitled")}</span>
          <span className="truncate text-caption-1-regular text-text-tertiary">
            {t(WINDOW_LABEL[item.window_kind])} ·{" "}
            {missed
              ? t("overview.todo.closedAt", { time: formatDateTime(item.closes_at, locale) })
              : t("overview.todo.closesAt", { time: formatDateTime(item.closes_at, locale) })}
          </span>
        </span>
        <RiArrowRightSLine className={cx("size-4 shrink-0 text-foreground-icon-tertiary", directionalIconClass(RiArrowRightSLine))} aria-hidden />
      </TargetLink>
    </li>
  );

  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          {t("overview.todo.title")}
          {total > 0 && <Chip variant="caption" color="yellow">{total}</Chip>}
        </span>
      }
    >
      {total === 0 ? (
        <p className="flex items-center gap-2 text-body-2-regular text-text-secondary">
          <RiCheckboxCircleLine className="size-4 text-status-lime-text" aria-hidden />
          {t("overview.todo.none")}
        </p>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {TODO_GROUPS.filter((g) => todo[g.key].length > 0).map((group) => (
            <TodoGroup key={group.key} title={t(group.label)} count={todo[group.key].length} tone={group.tone}>
              {todo[group.key].map(targetRow)}
            </TodoGroup>
          ))}
          {todo.accounts.length > 0 && (
            <TodoGroup title={t("overview.todo.accounts")} count={todo.accounts.length} tone="text-status-rose-text">
              {todo.accounts.map((account) => (
                <li key={account.account_id}>
                  <AppLink href="/accounts" className={ROW}>
                    <PostMark code={account.platform_code} platforms={platforms} />
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-body-2-medium text-text-primary">{account.display_name}</span>
                      <span className="text-caption-1-regular text-text-tertiary">
                        {t(account.status === "expired" ? "accounts.status.expired" : "accounts.status.expiring")}
                      </span>
                    </span>
                    <RiArrowRightSLine className={cx("size-4 shrink-0 text-foreground-icon-tertiary", directionalIconClass(RiArrowRightSLine))} aria-hidden />
                  </AppLink>
                </li>
              ))}
            </TodoGroup>
          )}
          {todo.metrics_due.length > 0 && (
            <TodoGroup title={t("overview.todo.metrics_due")} count={todo.metrics_due.length} tone="text-status-blue-text">
              {todo.metrics_due.map((item) => dueRow(item, false))}
            </TodoGroup>
          )}
          {todo.metrics_missed.length > 0 && (
            <TodoGroup title={t("overview.todo.metrics_missed")} count={todo.metrics_missed.length} tone="text-text-tertiary">
              {todo.metrics_missed.map((item) => dueRow(item, true))}
            </TodoGroup>
          )}
        </div>
      )}
    </Panel>
  );
}

/**
 * "下一个选题" (docs/06 §5): the five best-scored ideas still in the inbox. Scores are set by hand in
 * P1; the rule-based suggestions of P3 land in the same inbox.
 */
function NextIdeasPanel() {
  const { t } = useI18n();
  const ideas = useTopIdeas("inbox", 5);
  return (
    <Panel
      title={
        <span className="flex items-center justify-between gap-2">
          {t("overview.nextIdeas")}
          <AppLink
            href="/ideas"
            className="text-caption-1-medium text-text-secondary outline-none hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
          >
            {t("overview.allIdeas")}
          </AppLink>
        </span>
      }
    >
      {ideas.isPending ? (
        <Skeleton className="h-32" />
      ) : ideas.isError || ideas.data.items.length === 0 ? (
        <p className="text-body-2-regular text-text-tertiary">{t("overview.nextIdeasEmpty")}</p>
      ) : (
        <ol className="flex flex-col">
          {ideas.data.items.map((idea) => (
            <li key={idea.id}>
              <AppLink href="/ideas" className={ROW}>
                <RiLightbulbLine className="size-4 shrink-0 text-foreground-icon-tertiary" aria-hidden />
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-body-2-medium text-text-primary">{idea.title}</span>
                  {idea.topics.length > 0 && (
                    <span className="truncate text-caption-1-regular text-text-tertiary">
                      {idea.topics.map((topic) => `#${topic}`).join(" ")}
                    </span>
                  )}
                </span>
                <ScoreChip score={idea.score} />
              </AppLink>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}

function TodoGroup({ title, count, tone, children }: { title: string; count: number; tone: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <h3 className={cx("flex items-center gap-1.5 px-2 text-caption-1-semibold", tone)}>
        <RiAlertLine className="size-3.5" aria-hidden />
        {title} · {count}
      </h3>
      <ul className="flex flex-col">{children}</ul>
    </section>
  );
}

function RankPanel({ title, posts, platforms, empty }: { title: string; posts: PostMetrics[]; platforms: Platform[]; empty: string }) {
  const { t, locale } = useI18n();
  return (
    <Panel title={title}>
      {posts.length === 0 ? (
        <p className="text-body-2-regular text-text-tertiary">{empty}</p>
      ) : (
        <ol className="flex flex-col">
          {posts.map((post, i) => (
            <li key={post.target_id}>
              <AppLink href={`/contents/${post.content_id}`} className={ROW}>
                <span className="w-4 shrink-0 text-caption-1-medium text-text-tertiary tabular-nums">{i + 1}</span>
                <PostMark code={post.platform_code} platforms={platforms} />
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-body-2-medium text-text-primary">{post.content_title || t("contents.untitled")}</span>
                  <span className="truncate text-caption-1-regular text-text-tertiary">
                    {platformName(platforms.find((p) => p.code === post.platform_code), post.platform_code, locale)} ·{" "}
                    {formatDate(post.published_at, locale)}
                  </span>
                </span>
                <span className="shrink-0 text-body-2-medium text-text-primary tabular-nums">{formatRate(post.metrics?.er)}</span>
              </AppLink>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}

function BestPlatformPanel({ best, platforms }: { best: Schemas["BestPlatform"] | null; platforms: Platform[] }) {
  const { t, locale } = useI18n();
  return (
    <Panel title={t("overview.bestPlatform")}>
      {!best ? (
        <p className="text-body-2-regular text-text-tertiary">{t("overview.bestPlatformEmpty")}</p>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-3">
            <PlatformMark code={best.platform_code} platform={platforms.find((p) => p.code === best.platform_code)} />
            <div className="flex flex-col">
              <span className="text-headline-semibold text-text-primary">
                {platformName(platforms.find((p) => p.code === best.platform_code), best.platform_code, locale)}
              </span>
              <span className="text-caption-1-regular text-text-tertiary">
                {t("overview.medianEr", { value: formatRate(best.median_er) })}
              </span>
            </div>
          </div>
          <ul className="flex flex-col gap-1">
            {Object.entries(best.medians)
              .sort(([, a], [, b]) => b - a)
              .map(([code, value]) => (
                <li key={code} className="flex items-center justify-between gap-2 text-body-2-regular text-text-secondary">
                  <span>{platformName(platforms.find((p) => p.code === code), code, locale)}</span>
                  <span className="tabular-nums text-text-primary">{formatRate(value)}</span>
                </li>
              ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function CadencePanel({ cadence, due, missed }: { cadence: Schemas["CadenceWeek"][]; due: number; missed: number }) {
  const { t, locale } = useI18n();
  const max = Math.max(1, ...cadence.map((week) => week.posts));
  return (
    <Panel title={t("overview.cadence")}>
      <ul className="flex flex-col gap-2" aria-label={t("overview.cadence")}>
        {cadence.map((week) => (
          <li key={week.week_start_date} className="flex items-center gap-2 text-caption-1-regular">
            <span className="w-14 shrink-0 whitespace-nowrap text-text-tertiary">{formatDay(week.week_start_date, locale, false)}</span>
            <span className="relative h-2 min-w-8 flex-1 overflow-hidden rounded-full bg-background-tertiary-default">
              <span className="absolute inset-y-0 start-0 rounded-full bg-accent-500" style={{ width: `${(week.posts / max) * 100}%` }} />
            </span>
            <span className="shrink-0 whitespace-nowrap text-end text-text-secondary tabular-nums">
              {t("overview.cadenceWeek", { posts: week.posts, contents: week.contents })}
            </span>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2 border-t border-separator-border pt-3 text-caption-1-medium">
        <span className="flex items-center gap-1 text-text-secondary">
          <RiBarChartBoxLine className="size-3.5" aria-hidden />
          {t("overview.metricsDue", { count: due })}
        </span>
        {missed > 0 && <span className="text-text-tertiary">{t("overview.metricsMissed", { count: missed })}</span>}
      </div>
    </Panel>
  );
}

function ThisWeekPanel({ posts, weekStart, platforms }: { posts: PostMetrics[]; weekStart: string; platforms: Platform[] }) {
  const { t, locale } = useI18n();
  return (
    <Panel title={t("overview.thisWeek", { date: formatDay(weekStart, locale) })}>
      {posts.length === 0 ? (
        <p className="text-body-2-regular text-text-tertiary">{t("overview.thisWeekEmpty")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-body-2-regular">
            <thead>
              <tr className="text-caption-1-medium text-text-tertiary">
                <th className="py-1.5 pe-3 text-start font-medium">{t("overview.columns.post")}</th>
                <th className="px-2 py-1.5 text-end font-medium">{t("metrics.field.views")}</th>
                <th className="px-2 py-1.5 text-end font-medium">{t("metrics.field.likes")}</th>
                <th className="px-2 py-1.5 text-end font-medium">{t("metrics.field.comments")}</th>
                <th className="px-2 py-1.5 text-end font-medium">{t("performance.rate.er")}</th>
                <th className="py-1.5 ps-2 text-end font-medium">{t("overview.columns.reading")}</th>
              </tr>
            </thead>
            <tbody>
              {posts.map((post) => (
                <tr key={post.target_id} className="border-t border-separator-border text-text-primary">
                  <td className="py-2 pe-3">
                    <span className="flex items-center gap-2">
                      <PostMark code={post.platform_code} platforms={platforms} />
                      <span className="flex min-w-0 flex-col">
                        <AppLink
                          href={`/contents/${post.content_id}`}
                          className="truncate text-body-2-medium text-text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                        >
                          {post.content_title || t("contents.untitled")}
                        </AppLink>
                        <span className="flex items-center gap-1 text-caption-1-regular text-text-tertiary">
                          {post.account_name} · {formatDateTime(post.published_at, locale)}
                          {post.post_url && (
                            <a href={post.post_url} target="_blank" rel="noopener noreferrer" aria-label={t("publish.target.openPost")}>
                              <RiExternalLinkLine className="size-3.5" aria-hidden />
                            </a>
                          )}
                        </span>
                      </span>
                    </span>
                  </td>
                  <td className="px-2 py-2 text-end tabular-nums">{formatCount(post.metrics?.views, locale)}</td>
                  <td className="px-2 py-2 text-end tabular-nums">{formatCount(post.metrics?.likes, locale)}</td>
                  <td className="px-2 py-2 text-end tabular-nums">{formatCount(post.metrics?.comments, locale)}</td>
                  <td className="px-2 py-2 text-end tabular-nums">{formatRate(post.metrics?.er)}</td>
                  <td className="py-2 ps-2 text-end text-caption-1-regular text-text-tertiary">
                    {post.metrics ? (
                      `${t(WINDOW_LABEL[post.metrics.window_kind])} · ${formatRelative(post.metrics.captured_at, locale)}`
                    ) : (
                      <TargetLink targetId={post.target_id} jobId={post.job_id}>
                        <span className="ms-auto text-caption-1-medium text-text-secondary underline underline-offset-2">
                          {t("overview.enterNumbers")}
                        </span>
                      </TargetLink>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
