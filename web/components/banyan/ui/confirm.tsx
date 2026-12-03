"use client";

import { RiDeleteBinLine } from "@remixicon/react";
import { useState, type ComponentType } from "react";

import { Button } from "@/components/base/buttons/button";
import { errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";

import { FormError } from "./form-error";
import { Modal } from "./modal";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;

/**
 * Confirmation for a consequential step: says what goes and what stays. Destructive by default; a
 * grant (making someone an administrator) passes `variant="primary"` and its own icon.
 */
export function ConfirmDelete({
  isOpen,
  onClose,
  title,
  description,
  confirmLabel,
  onConfirm,
  icon = RiDeleteBinLine,
  variant = "danger",
}: {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  description: string;
  confirmLabel: string;
  onConfirm: () => Promise<unknown>;
  icon?: IconComponent;
  variant?: "danger" | "primary";
}) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <Modal isOpen={isOpen} onClose={onClose} title={title} description={description}>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          {t("common.cancel")}
        </Button>
        <Button
          variant={variant}
          leadingIcon={icon}
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              await onConfirm();
              onClose();
            } catch (err) {
              setError(errorMessage(err, t));
            } finally {
              setBusy(false);
            }
          }}
        >
          {confirmLabel}
        </Button>
      </div>
    </Modal>
  );
}
