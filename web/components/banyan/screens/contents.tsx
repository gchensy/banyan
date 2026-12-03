"use client";

import { RiAddLine, RiFileList3Line, RiFilterOffLine, RiRobot2Line, RiSearchLine } from "@remixicon/react";
import { useRef, useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import {
  CONTENT_STATUSES,
  CONTENT_TYPES,
  platformName,
  useContents,
  usePlatforms,
  type ContentFilter,
  type ContentStatus,
  type ContentType,
} from "@/lib/queries";
import { useDebounced } from "@/lib/use-debounced";
import { cx } from "@/utils/cx";

import { CreateContent } from "../contents/create-content";
import { CONTENT_STATUS, ContentStatusChip, contentTypeLabel, StatusDotMark, VARIANT_STATUS } from "../contents/labels";
import { PageHeader } from "../page";
import { PlatformMark } from "../platform-mark";
import { SelectField } from "../ui/select-field";
import { EmptyState, ErrorState, Skeleton } from "../ui/states";

const PAGE_SIZE = 20;
const ALL = "all";

/** `/contents`: every master draft with its platforms' review state (docs/10 §3). */
export function ContentsScreen() {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const results = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<ContentStatus | null>(null);
  const [type, setType] = useState<ContentType | null>(null);
  const [platform, setPlatform] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const debouncedQ = useDebounced(q.trim());

  // The page belongs to the filter it was chosen under (as on the material library).
  const filterKey = JSON.stringify([status, type, platform, debouncedQ]);
  const [paging, setPaging] = useState({ key: filterKey, page: 1 });
  const page = paging.key === filterKey ? paging.page : 1;
  const filter: ContentFilter = {
    status,
    content_type: type,
    platform,
    q: debouncedQ,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const contents = useContents(filter);
  const filtered = Boolean(status || type || platform || debouncedQ);
  const total = contents.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  function clearFilters() {
    setStatus(null);
    setType(null);
    setPlatform(null);
    setQ("");
  }

  const newButton = (
    <Button size="small" leadingIcon={RiAddLine} disabled={!platforms.data} onClick={() => setCreating(true)}>
      {t("contents.new")}
    </Button>
  );

  return (
    <>
      <PageHeader title={t("contents.title")} subtitle={t("contents.subtitle")} actions={newButton} />

      <section aria-label={t("materials.filters")} className="grid gap-3 px-1 sm:grid-cols-2 xl:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))]">
        <Input
          aria-label={t("contents.search")}
          placeholder={t("contents.search")}
          leadingIcon={RiSearchLine}
          value={q}
          onChange={setQ}
          type="search"
          size="small"
        />
        <SelectField
          size="sm"
          value={status ?? ALL}
          onChange={(value) => setStatus(value === ALL ? null : (value as ContentStatus))}
          options={[
            { id: ALL, label: t("contents.allStatuses") },
            ...CONTENT_STATUSES.map((id) => ({ id, label: t(CONTENT_STATUS[id].label) })),
          ]}
        />
        <SelectField
          size="sm"
          value={type ?? ALL}
          onChange={(value) => setType(value === ALL ? null : (value as ContentType))}
          options={[
            { id: ALL, label: t("contents.allTypes") },
            ...CONTENT_TYPES.map((id) => ({ id, label: t(contentTypeLabel(id)) })),
          ]}
        />
        <SelectField
          size="sm"
          value={platform ?? ALL}
          onChange={(value) => setPlatform(value === ALL ? null : value)}
          options={[
            { id: ALL, label: t("contents.allPlatforms") },
            ...(platforms.data ?? []).map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
          ]}
        />
      </section>

      {contents.isPending ? (
        <Skeleton className="h-[320px]" />
      ) : contents.isError ? (
        <ErrorState error={contents.error} onRetry={() => void contents.refetch()} />
      ) : contents.data.items.length === 0 ? (
        filtered ? (
          <EmptyState
            icon={RiFilterOffLine}
            title={t("contents.noMatchTitle")}
            body={t("materials.noMatchBody")}
            action={
              <Button variant="secondary" size="small" onClick={clearFilters}>
                {t("materials.clearFilters")}
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={RiFileList3Line}
            title={t("contents.emptyTitle")}
            body={t("contents.emptyBody")}
            action={
              <Button size="small" leadingIcon={RiAddLine} disabled={!platforms.data} onClick={() => setCreating(true)}>
                {t("contents.newFirst")}
              </Button>
            }
          />
        )
      ) : (
        <div ref={results} className="flex scroll-mt-3 flex-col gap-3">
          <span className="px-1 text-caption-1-medium text-text-tertiary" aria-live="polite">
            {t("contents.count", { count: total })}
          </span>
          <div
            className={cx(
              "overflow-hidden rounded-2xl bg-background-primary-default shadow-xs dark:bg-background-secondary-default",
              contents.isPlaceholderData && "opacity-60 transition-opacity",
            )}
          >
            <Table aria-label={t("contents.title")} size="sm">
              <TableHeader>
                <TableColumn isRowHeader>{t("fields.title")}</TableColumn>
                <TableColumn>{t("contents.columns.type")}</TableColumn>
                <TableColumn>{t("contents.columns.platforms")}</TableColumn>
                <TableColumn>{t("contents.columns.status")}</TableColumn>
                <TableColumn>{t("contents.columns.updated")}</TableColumn>
              </TableHeader>
              <TableBody>
                {contents.data.items.map((item) => (
                  <TableRow
                    key={item.id}
                    id={item.id}
                    href={`/contents/${item.id}`}
                    className="cursor-pointer hover:bg-background-secondary-hover"
                  >
                    <TableCell>
                      <span className="flex min-w-0 max-w-[420px] flex-col">
                        <span className="truncate text-body-medium text-text-primary">
                          {item.title || t("contents.untitled")}
                        </span>
                        {item.summary && (
                          <span className="truncate text-caption-1-regular text-text-tertiary">{item.summary}</span>
                        )}
                      </span>
                    </TableCell>
                    <TableCell>
                      <span className="text-body-2-regular text-text-secondary">{t(contentTypeLabel(item.content_type))}</span>
                    </TableCell>
                    <TableCell>
                      <span className="flex flex-wrap items-center gap-1.5">
                        {item.variants.length === 0 && <span className="text-caption-1-regular text-text-tertiary">—</span>}
                        {item.variants.map((v) => {
                          const p = platforms.data?.find((x) => x.code === v.platform_code);
                          const label = `${platformName(p, v.platform_code, locale)}: ${t(VARIANT_STATUS[v.status].label)}`;
                          return (
                            <span
                              key={v.platform_code}
                              title={label}
                              className="inline-flex items-center gap-1 rounded-md bg-background-secondary-default py-0.5 ps-0.5 pe-1.5"
                            >
                              <PlatformMark code={v.platform_code} platform={p} size="sm" className="size-5" />
                              <StatusDotMark status={v.status} />
                              {v.agent_modified && <RiRobot2Line className="size-3 text-status-purple-text" aria-hidden />}
                              <span className="sr-only">{label}</span>
                            </span>
                          );
                        })}
                      </span>
                    </TableCell>
                    <TableCell>
                      <ContentStatusChip status={item.status} />
                    </TableCell>
                    <TableCell>
                      <span className="whitespace-nowrap text-body-2-regular text-text-tertiary">
                        {formatRelative(item.updated_at, locale)}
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
                setPaging({ key: filterKey, page: next });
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

      {creating && platforms.data && <CreateContent platforms={platforms.data} onClose={() => setCreating(false)} />}
    </>
  );
}
