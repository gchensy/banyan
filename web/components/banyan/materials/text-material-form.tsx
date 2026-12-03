"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, errorMessage } from "@/lib/api";
import { parseTags } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import { keys, TEXT_KINDS, type Material, type TextKind } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { KIND_ICON, kindLabel } from "./kinds";

const HELP: Record<TextKind, { about: MessageKey; title: MessageKey; body: MessageKey }> = {
  hook: { about: "materials.text.hookAbout", title: "materials.text.hookTitle", body: "materials.text.hookBody" },
  tagset: { about: "materials.text.tagsetAbout", title: "materials.text.tagsetTitle", body: "materials.text.tagsetHint" },
  template: {
    about: "materials.text.templateAbout",
    title: "materials.text.templateTitle",
    body: "materials.text.templateHint",
  },
  note: { about: "materials.text.noteAbout", title: "materials.text.noteTitle", body: "materials.text.noteBody" },
};

/** A hook, tag set, template or note (docs/07 §6), written straight into the library. */
export function TextMaterialForm({
  initialKind,
  onClose,
  onCreated,
}: {
  initialKind: TextKind;
  onClose: () => void;
  onCreated: (material: Material) => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [kind, setKind] = useState<TextKind>(initialKind);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const help = HELP[kind];

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!body.trim()) {
      setError(t("errors.EMPTY_BODY"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const material = await api<Material>("/materials/text", {
        body: { kind, title: title.trim(), body, tags: parseTags(tags) },
      });
      await client.invalidateQueries({ queryKey: keys.materialsAll });
      notify(t("materials.text.created"));
      onCreated(material);
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} wide title={t("materials.text.title")} description={t(help.about)}>
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate>
        <SegmentedControl
          aria-label={t("fields.kind")}
          selectedKeys={new Set([kind])}
          onSelectionChange={(selected) => {
            const value = [...selected][0] as TextKind | undefined;
            if (value) setKind(value);
          }}
          className="w-full [&>button]:flex-1"
        >
          {TEXT_KINDS.map((id) => {
            const Icon = KIND_ICON[id];
            return (
              <SegmentedControlItem key={id} id={id}>
                <span className="flex items-center gap-1.5">
                  <Icon className="size-4" aria-hidden />
                  {t(kindLabel(id))}
                </span>
              </SegmentedControlItem>
            );
          })}
        </SegmentedControl>
        <Input label={t("fields.title")} placeholder={t(help.title)} value={title} onChange={setTitle} maxLength={200} autoFocus />
        <Textarea
          label={t("fields.body")}
          hint={t(help.body)}
          value={body}
          onChange={setBody}
          rows={kind === "tagset" ? 6 : 5}
          autoResize
          maxRows={14}
          maxLength={100_000}
          isRequired
        />
        <Input
          label={t("fields.tags")}
          hint={t("materials.tagsHint")}
          placeholder={t("materials.tagsPlaceholder")}
          value={tags}
          onChange={setTags}
        />
        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" disabled={busy || !body.trim()}>
            {t("materials.text.create")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
