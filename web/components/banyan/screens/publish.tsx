"use client";

import { RiCalendarLine, RiFileList3Line, RiFilterOffLine, RiSendPlaneLine } from "@remixicon/react";
import { useRef, useState } from "react";

import { Chip } from "@/components/base/badges/chip";
import { StatusDot } from "@/components/base/badges/status-dot";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Pagination } from "@/components/base/pagination/pagination";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { nextListPoll } from "@/lib/publish";
import { JOB_STATUSES, useJobs, type JobFilter, type JobStatus, type TargetState } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { appLink } from "../link";
import { PageHeader } from "../page";
import { JOB_STATUS, JobStatusChip, STATE_ORDER, TARGET_STATE } from "../publish/labels";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 20;
const ALL = "all";

/** `/publish`: the publish center's job list, newest first (docs/10 §3). */
export function PublishScreen() {
  const { t, locale } = useI18n();
  const results = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<JobStatus | null>(null);
  const [paging, setPaging] = useState({ status, page: 1 });
  const page = paging.status === status ? paging.page : 1;
  const filter: JobFilter = { status, content_id: null, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE };
  const jobs = useJobs(filter);
  const total = jobs.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const live = !jobs.isError && nextListPoll(jobs.data?.items) !== false;

  return (
    <>
      <PageHeader
        title={t("publish.title")}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <span>{t("publish.subtitle")}</span>
            {live && (
              <span className="inline-flex items-center gap-1.5 text-caption-1-medium text-text-secondary">
                <StatusDot color="green" />
                {t("publish.job.live")}
              </span>
            )}
          </span>
        }
        actions={
          <>
            <ButtonLink variant="secondary" size="small" leadingIcon={RiCalendarLine} {...appLink("/calendar")}>
              {t("nav.calendar")}
            </ButtonLink>
            <SelectField
              size="sm"
              className="w-44"
              value={status ?? ALL}
              onChange={(value) => setStatus(value === ALL ? null : (value as JobStatus))}
              options={[
                { id: ALL, label: t("publish.allStatuses") },
                ...JOB_STATUSES.map((id) => ({ id, label: t(JOB_STATUS[id].label) })),
              ]}
            />
          </>
        }
      />
      {jobs.isPending ? (
        <Skeleton className="h-[320px]" />
      ) : jobs.isError ? (
        <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} />
      ) : jobs.data.items.length === 0 ? (
        status ? (
          <EmptyState
            icon={RiFilterOffLine}
            title={t("publish.noMatchTitle")}
            action={
              <Button variant="secondary" size="small" onClick={() => setStatus(null)}>
                {t("materials.clearFilters")}
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={RiSendPlaneLine}
            title={t("publish.emptyTitle")}
            body={t("publish.emptyBody")}
            action={
              <ButtonLink size="small" leadingIcon={RiFileList3Line} {...appLink("/contents")}>
                {t("publish.toContents")}
              </ButtonLink>
            }
          />
        )
      ) : (
        <div ref={results} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("publish.count", { count: total })}
          </span>
          <div
            className={cx(
              "overflow-hidden rounded-2xl bg-background-primary-default shadow-xs dark:bg-background-secondary-default",
              jobs.isPlaceholderData && "opacity-60 transition-opacity",
            )}
          >
            <Table aria-label={t("publish.title")} size="sm">
              <TableHeader>
                <TableColumn isRowHeader>{t("publish.columns.content")}</TableColumn>
                <TableColumn>{t("publish.columns.status")}</TableColumn>
                <TableColumn>{t("publish.columns.targets")}</TableColumn>
                <TableColumn>{t("publish.columns.when")}</TableColumn>
              </TableHeader>
              <TableBody>
                {jobs.data.items.map((job) => (
                  <TableRow
                    key={job.id}
                    id={job.id}
                    href={`/publish/${job.id}`}
                    className="cursor-pointer hover:bg-background-secondary-hover"
                  >
                    <TableCell>
                      <span className="block max-w-[420px] truncate text-body-medium text-text-primary">
                        {job.content_title || t("contents.untitled")}
                      </span>
                    </TableCell>
                    <TableCell>
                      <JobStatusChip status={job.status} />
                    </TableCell>
                    <TableCell>
                      <span className="flex flex-wrap gap-1">
                        {STATE_ORDER.filter((state) => job.states[state]).map((state: TargetState) => (
                          <Chip key={state} variant="caption" color={TARGET_STATE[state].color}>
                            {t(TARGET_STATE[state].label)} {job.states[state]}
                          </Chip>
                        ))}
                      </span>
                    </TableCell>
                    <TableCell>
                      <span className="whitespace-nowrap text-body-2-regular text-text-tertiary">
                        {job.scheduled_at
                          ? t("publish.job.scheduledFor", { time: formatDateTime(job.scheduled_at, locale) })
                          : formatDateTime(job.created_at, locale)}
                      </span>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {totalPages > 1 && (
            <Pagination
              page={page}
              totalPages={totalPages}
              onChange={(next) => {
                setPaging({ status, page: next });
                results.current?.scrollIntoView({ block: "start", behavior: "smooth" });
              }}
              previousLabel={t("common.previous")}
              nextLabel={t("common.next")}
              aria-label={t("common.pagination")}
              className="justify-center"
            />
          )}
        </div>
      )}
    </>
  );
}
