"use client";

import { RiErrorWarningLine, RiRefreshLine } from "@remixicon/react";
import type { ComponentType, ReactNode } from "react";

import { Button } from "@/components/base/buttons/button";
import { errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

export function Skeleton({ className }: { className?: string }) {
  return <div className={cx("animate-pulse rounded-2xl bg-background-secondary-default", className)} aria-hidden />;
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { t } = useI18n();
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-2xl bg-background-secondary-default px-6 py-16 text-center">
      <RiErrorWarningLine className="size-8 text-foreground-icon-tertiary" aria-hidden />
      <div className="flex flex-col gap-1">
        <p className="text-headline-medium text-text-primary">{t("common.loadFailed")}</p>
        <p className="text-body-regular text-text-secondary">{errorMessage(error, t)}</p>
      </div>
      {onRetry && (
        <Button variant="secondary" size="small" leadingIcon={RiRefreshLine} onClick={onRetry}>
          {t("common.retry")}
        </Button>
      )}
    </div>
  );
}

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;

/** Every list has an empty state that says what goes here and offers the next step (docs/10 §8). */
export function EmptyState({
  icon: Icon,
  title,
  body,
  action,
}: {
  icon: IconComponent;
  title: string;
  body?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-2xl bg-background-secondary-default px-6 py-16 text-center">
      <span className="flex size-12 items-center justify-center rounded-2xl bg-background-primary-default shadow-xs">
        <Icon className="size-6 text-foreground-icon-secondary" aria-hidden />
      </span>
      <div className="flex max-w-[420px] flex-col gap-1">
        <p className="text-headline-medium text-text-primary">{title}</p>
        {body && <p className="text-body-regular text-text-secondary">{body}</p>}
      </div>
      {action}
    </div>
  );
}
