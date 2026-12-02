import { useId } from "react";

import { cx } from "@/utils/cx";

/** Banyan mark: one canopy over several trunks, the tree that grows into a grove. */
export function BanyanMark({ className }: { className?: string }) {
  const id = useId();
  return (
    <svg viewBox="0 0 32 32" className={cx("size-8 shrink-0", className)} aria-hidden>
      <defs>
        <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--color-accent-500)" />
          <stop offset="100%" stopColor="var(--color-accent-700)" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill={`url(#${id}-bg)`} />
      <path d="M6.5 14.5 C 8 8.5, 24 8.5, 25.5 14.5 Z" fill="white" />
      <path d="M16 14.5 V 24.5 M10.5 14.5 V 24.5 M21.5 14.5 V 24.5" stroke="white" strokeWidth="2" strokeLinecap="round" />
      <path d="M8 24.5 H 24" stroke="white" strokeOpacity="0.4" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
