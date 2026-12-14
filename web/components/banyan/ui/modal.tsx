"use client";

import type { ReactNode } from "react";
import { Dialog, Heading, Modal as AriaModal, ModalOverlay } from "react-aria-components";

import { CloseButton } from "@/components/base/buttons/close-button";
import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

/** A centred dialog on BoardUI surfaces, built on React Aria's modal primitives (as in kivi-ui). */
export function Modal({
  isOpen,
  onClose,
  title,
  description,
  children,
  footer,
  wide = false,
  size,
  dismissable = true,
}: {
  isOpen: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  /** Optional sticky footer pinned below the scrollable body (ideal for tall forms). */
  footer?: ReactNode;
  /** A wider dialog for forms with several sections. */
  wide?: boolean;
  /** Explicit dialog width preset; overrides `wide` when provided. */
  size?: "default" | "wide" | "xl";
  /** False keeps it open on an outside click or Escape, for something that must not be lost by accident. */
  dismissable?: boolean;
}) {
  const { t } = useI18n();
  const resolvedSize = size ?? (wide ? "wide" : "default");
  return (
    <ModalOverlay
      isOpen={isOpen}
      onOpenChange={(open) => !open && onClose()}
      isDismissable={dismissable}
      isKeyboardDismissDisabled={!dismissable}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
    >
      <AriaModal
        className={cx(
          "flex max-h-[90dvh] w-full flex-col overflow-hidden rounded-3xl border border-border-button-default bg-background-primary-default shadow-2xl outline-none dark:bg-background-secondary-default",
          resolvedSize === "xl" ? "max-w-[920px]" : resolvedSize === "wide" ? "max-w-[640px]" : "max-w-[440px]",
        )}
      >
        <Dialog className="flex min-h-0 flex-1 flex-col outline-none">
          <div className="flex shrink-0 items-start justify-between gap-3 px-6 pt-6 pb-4">
            <div className="flex min-w-0 flex-col gap-1">
              <Heading slot="title" className="text-title-3-semibold text-text-primary">
                {title}
              </Heading>
              {description && <p className="text-body-2-regular text-text-secondary">{description}</p>}
            </div>
            <CloseButton size="xs" aria-label={t("common.close")} onClick={onClose} />
          </div>
          <div className={cx("min-h-0 flex-1 overflow-y-auto px-6", footer ? "pb-5" : "pb-6")}>{children}</div>
          {footer && (
            <div className="shrink-0 border-t border-separator-border px-6 py-4">{footer}</div>
          )}
        </Dialog>
      </AriaModal>
    </ModalOverlay>
  );
}
