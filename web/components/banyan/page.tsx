import type { ReactNode } from "react";

import { cx } from "@/utils/cx";

/** Page heading row: title, subtitle and actions above the content. */
export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-3 px-1">
      <div className="flex min-w-0 flex-col gap-1">
        <h1 className="text-title-2-medium text-text-primary">{title}</h1>
        {subtitle && <p className="text-body-regular text-text-secondary">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

/** A titled card on the secondary surface, matching BoardUI's chart cards. */
export function Panel({ title, children, className }: { title?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cx("flex min-w-0 flex-col gap-3 rounded-2xl bg-background-secondary-default p-4", className)}>
      {title && <h2 className="text-headline-medium text-text-primary">{title}</h2>}
      {children}
    </section>
  );
}
