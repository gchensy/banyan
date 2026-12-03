"use client";

import { useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import type { Variant } from "@/lib/queries";

import { Modal } from "../ui/modal";
import { draftFrom, fieldDiffers, MERGE_FIELDS, type Draft, type MergeField } from "./draft";

type Side = "mine" | "theirs";

function show(field: MergeField, draft: Draft, empty: string): string {
  switch (field) {
    case "tags":
      return parseTags(draft.tags).join(", ") || empty;
    case "thread":
      return draft.thread.length ? draft.thread.map((item, i) => `${i + 2}/ ${item}`).join("\n\n") : empty;
    case "media":
      return draft.media.length ? draft.media.map((m) => `${m.role === "cover" ? "▣ " : ""}${m.title || m.material_id}`).join("\n") : empty;
    default:
      return draft[field] || empty;
  }
}

/**
 * After `409 VERSION_CONFLICT`: someone, or an agent, saved this variant after the person started
 * editing it. Nothing is overwritten: field by field, the person keeps their text or takes the saved
 * one, and the result becomes a draft on top of the new version, to review and save (docs/10 §4).
 */
export function MergeDialog({
  mine,
  theirs,
  onClose,
  onApply,
}: {
  mine: Draft;
  theirs: Variant;
  onClose: () => void;
  onApply: (merged: Draft) => void;
}) {
  const { t } = useI18n();
  const saved = draftFrom(theirs);
  const fields = MERGE_FIELDS.filter((field) => fieldDiffers(field, mine, saved));
  const [choice, setChoice] = useState<Record<string, Side>>(() => Object.fromEntries(fields.map((f) => [f, "mine"])));
  const empty = t("editor.merge.empty");

  function merged(): Draft {
    const result = { ...saved };
    for (const field of fields) {
      if (choice[field] !== "mine") continue;
      if (field === "tags") result.tags = mine.tags;
      else if (field === "thread") result.thread = mine.thread;
      else if (field === "media") result.media = mine.media;
      else result[field] = mine[field];
    }
    return result;
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={t("editor.merge.title")}
      description={t("editor.merge.description", { version: theirs.version })}
      wide
    >
      {fields.length === 0 ? (
        <p className="text-body-regular text-text-secondary">{t("editor.merge.same")}</p>
      ) : (
        <div className="flex flex-col gap-4">
          {fields.map((field) => (
            <section key={field} className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-body-medium text-text-primary">{t(`editor.merge.field.${field}`)}</span>
                <SegmentedControl
                  aria-label={t(`editor.merge.field.${field}`)}
                  selectedKeys={[choice[field]]}
                  onSelectionChange={(keys) => {
                    const [key] = [...keys];
                    if (key) setChoice((previous) => ({ ...previous, [field]: key as Side }));
                  }}
                >
                  <SegmentedControlItem id="mine">{t("editor.merge.keepMine")}</SegmentedControlItem>
                  <SegmentedControlItem id="theirs">{t("editor.merge.takeTheirs")}</SegmentedControlItem>
                </SegmentedControl>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {(["mine", "theirs"] as const).map((side) => (
                  <div
                    key={side}
                    className={
                      choice[field] === side
                        ? "flex flex-col gap-1 rounded-xl border border-accent-500 bg-background-primary-default p-2.5 dark:bg-background-tertiary-default"
                        : "flex flex-col gap-1 rounded-xl border border-border-button-default p-2.5 opacity-70"
                    }
                  >
                    <span className="text-caption-1-medium text-text-tertiary">
                      {side === "mine" ? t("editor.merge.mine") : t("editor.merge.theirs", { version: theirs.version })}
                    </span>
                    <p className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-body-2-regular text-text-primary">
                      {show(field, side === "mine" ? mine : saved, empty)}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>
          {t("common.cancel")}
        </Button>
        <Button onClick={() => onApply(merged())}>{t("editor.merge.apply")}</Button>
      </div>
    </Modal>
  );
}
