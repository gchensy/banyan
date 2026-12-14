import { useId } from "react";

import { cx } from "@/utils/cx";

/** Banyan mark: four symmetrical botanical leaves radiating from one hub (one draft, every platform). */
export function BanyanMark({ className }: { className?: string }) {
  const id = useId();
  return (
    <svg viewBox="0 0 64 64" className={cx("size-8 shrink-0", className)} aria-hidden>
      <defs>
        <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#27272a" />
          <stop offset="100%" stopColor="#09090b" />
        </linearGradient>
        <radialGradient id={`${id}-sheen`} cx="25%" cy="15%" r="70%">
          <stop offset="0%" stopColor="#60a5fa" stopOpacity="0.2" />
          <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
        </radialGradient>
      </defs>
      <rect x="0.5" y="0.5" width="63" height="63" rx="16" fill={`url(#${id}-bg)`} />
      <rect
        x="0.5"
        y="0.5"
        width="63"
        height="63"
        rx="16"
        fill={`url(#${id}-sheen)`}
        stroke="#ffffff"
        strokeOpacity="0.16"
        strokeWidth="1"
      />
      <path d="M30 30 V19 C30 14.5 26.5 12 22 12 H15 V19 C15 25.5 20.5 30 30 30 Z" fill="#60a5fa" />
      <path d="M34 30 V19 C34 14.5 37.5 12 42 12 H49 V19 C49 25.5 43.5 30 34 30 Z" fill="#2563eb" />
      <path d="M30 34 V45 C30 49.5 26.5 52 22 52 H15 V45 C15 38.5 20.5 34 30 34 Z" fill="#2563eb" />
      <path d="M34 34 V45 C34 49.5 37.5 52 42 52 H49 V45 C49 38.5 43.5 34 34 34 Z" fill="#60a5fa" />
    </svg>
  );
}
