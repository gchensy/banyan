"use client";

import { RiCheckLine, RiInformationLine } from "@remixicon/react";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

type Tone = "success" | "info";

interface NoticeState {
  text: string;
  tone: Tone;
  /** Distinguishes two identical notices in a row, so the second restarts the timer. */
  serial: number;
}

const NoticeContext = createContext<((text: string, tone?: Tone) => void) | null>(null);

/** A short-lived confirmation at the bottom of the screen ("saved", "already in the library"). */
export function NoticeProvider({ children }: { children: ReactNode }) {
  const [notice, setNotice] = useState<NoticeState | null>(null);
  const notify = useCallback((text: string, tone: Tone = "success") => {
    setNotice((previous) => ({ text, tone, serial: (previous?.serial ?? 0) + 1 }));
  }, []);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const Icon = notice?.tone === "info" ? RiInformationLine : RiCheckLine;
  return (
    <NoticeContext.Provider value={notify}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed inset-x-0 bottom-5 z-[60] flex justify-center px-4 sm:inset-x-auto sm:end-5 sm:justify-end"
      >
        {notice && (
          <div
            key={notice.serial}
            role="status"
            className="flex items-center gap-2 rounded-full border border-border-button-default bg-background-primary-default px-4 py-2 text-body-2-medium text-text-primary shadow-xl dark:bg-background-secondary-default"
          >
            <Icon
              className={notice.tone === "info" ? "size-4 shrink-0 text-foreground-icon-secondary" : "size-4 shrink-0 text-status-lime-text"}
              aria-hidden
            />
            {notice.text}
          </div>
        )}
      </div>
    </NoticeContext.Provider>
  );
}

export function useNotice(): (text: string, tone?: Tone) => void {
  const notify = useContext(NoticeContext);
  if (!notify) throw new Error("useNotice must be used inside NoticeProvider");
  return notify;
}
