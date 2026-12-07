"use client";

import type { ReactNode } from "react";
import { Dialog, Heading, Modal as AriaModal, ModalOverlay } from "react-aria-components";

import { CloseButton } from "@/components/base/buttons/close-button";
import { useI18n } from "@/lib/i18n/provider";
import { cx } from "@/utils/cx";

/**
 * A panel along the inline end of the screen for a detail view that keeps the list in sight
 * (docs/10 §2, `drawer`). The header and footer stay put; the body scrolls.
 */
export function Drawer({
  isOpen,
  onClose,
  title,
  children,
  footer,
  wide = false,
  dismissable = true,
}: {
  isOpen: boolean;
  onClose: () => void;
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  /** A wider drawer for structured logs or JSON payloads. */
  wide?: boolean;
  /** False keeps the drawer open on an outside click or Escape while a nested dialog is open. */
  dismissable?: boolean;
}) {
  const { t } = useI18n();
  return (
    <ModalOverlay
      isOpen={isOpen}
      onOpenChange={(open) => !open && onClose()}
      isDismissable={dismissable}
      isKeyboardDismissDisabled={!dismissable}
      className="fixed inset-0 z-50 flex justify-end bg-black/30"
    >
      <AriaModal className={cx("flex h-full w-full p-2 outline-none sm:p-3", wide ? "max-w-[640px]" : "max-w-[480px]")}>
        <Dialog className="flex h-full w-full flex-col overflow-hidden rounded-3xl border border-border-button-default bg-background-primary-default shadow-2xl outline-none dark:bg-background-secondary-default">
          <div className="flex items-start justify-between gap-3 px-5 pt-5 pb-3">
            <Heading slot="title" className="min-w-0 break-words text-title-3-semibold text-text-primary">
              {title}
            </Heading>
            <CloseButton size="xs" aria-label={t("common.close")} onClick={onClose} />
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-5 pb-5">{children}</div>
          {footer && (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-separator-border px-5 py-3">
              {footer}
            </div>
          )}
        </Dialog>
      </AriaModal>
    </ModalOverlay>
  );
}
