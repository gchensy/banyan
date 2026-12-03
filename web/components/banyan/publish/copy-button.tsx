"use client";

import { RiCheckLine, RiFileCopyLine } from "@remixicon/react";
import { useEffect, useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { useI18n } from "@/lib/i18n/provider";

/**
 * Copy text, falling back to a hidden textarea where the Clipboard API is not available (Banyan
 * served over plain HTTP on a LAN address is not a secure context).
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the old way.
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } finally {
    area.remove();
  }
  return ok;
}

/**
 * A copy button with "copied" feedback (docs/10 §7). `done` marks a step already copied on an
 * earlier visit, so the person sees how far they got.
 */
export function CopyButton({
  text,
  label,
  done = false,
  onCopied,
  disabled,
}: {
  text: string;
  label: string;
  done?: boolean;
  onCopied?: () => void;
  disabled?: boolean;
}) {
  const { t } = useI18n();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  useEffect(() => {
    if (state === "idle") return;
    const timer = window.setTimeout(() => setState("idle"), 1800);
    return () => window.clearTimeout(timer);
  }, [state]);

  return (
    <Button
      variant="secondary"
      size="small"
      disabled={disabled}
      leadingIcon={state === "copied" || (done && state === "idle") ? RiCheckLine : RiFileCopyLine}
      onClick={async () => {
        const ok = await copyText(text);
        setState(ok ? "copied" : "failed");
        if (ok) onCopied?.();
      }}
      aria-live="polite"
    >
      {state === "copied" ? t("publish.copy.copied") : state === "failed" ? t("publish.copy.failed") : label}
    </Button>
  );
}
