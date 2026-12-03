"use client";

import { RiSave3Line } from "@remixicon/react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { CONTENT_TYPES, type Content, type ContentType } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { SelectField } from "../ui/select-field";
import { contentTypeLabel } from "./labels";

export interface MasterFields {
  title: string;
  summary: string;
  body_md: string;
  /** As typed, comma-separated. */
  topics: string;
}

export function masterFrom(content: Content): MasterFields {
  return { title: content.title, summary: content.summary, body_md: content.body_md, topics: content.topics.join(", ") };
}

/** Only what changed, for `PATCH /contents/{id}`. */
export function masterChanges(fields: MasterFields, content: Content): Record<string, unknown> {
  const before = masterFrom(content);
  const changes: Record<string, unknown> = {};
  if (fields.title !== before.title) changes.title = fields.title;
  if (fields.summary !== before.summary) changes.summary = fields.summary;
  if (fields.body_md !== before.body_md) changes.body_md = fields.body_md;
  const topics = parseTags(fields.topics);
  if (topics.join("\n") !== content.topics.join("\n")) changes.topics = topics;
  return changes;
}

/**
 * The left column: the platform-neutral master draft (docs/05 §2). New facts go here; variants only
 * adapt it. The post type is saved on its own, after a confirmation, because it re-checks every
 * variant.
 */
export function MasterPanel({
  content,
  fields,
  dirty,
  saving,
  error,
  onChange,
  onSave,
  onTypeChange,
}: {
  content: Content;
  fields: MasterFields;
  dirty: boolean;
  saving: boolean;
  error: string | null;
  onChange: (fields: MasterFields) => void;
  onSave: () => void;
  onTypeChange: (type: ContentType) => void;
}) {
  const { t } = useI18n();
  const set = (name: keyof MasterFields) => (value: string) => onChange({ ...fields, [name]: value });
  return (
    <div className="flex flex-col gap-4">
      <SelectField
        label={t("editor.master.type")}
        value={content.content_type}
        onChange={(value) => value !== content.content_type && onTypeChange(value as ContentType)}
        options={CONTENT_TYPES.map((id) => ({ id, label: t(contentTypeLabel(id)) }))}
        hint={t("editor.master.typeHint")}
      />
      <Input label={t("fields.title")} value={fields.title} onChange={set("title")} />
      <Textarea
        label={t("editor.master.summary")}
        value={fields.summary}
        onChange={set("summary")}
        rows={2}
        autoResize
        maxRows={6}
      />
      <Textarea
        label={t("editor.master.body")}
        hint={t("editor.master.bodyHint")}
        value={fields.body_md}
        onChange={set("body_md")}
        rows={12}
        autoResize
        maxRows={40}
      />
      <Input
        label={t("editor.master.topics")}
        hint={t("materials.tagsHint")}
        value={fields.topics}
        onChange={set("topics")}
      />
      <FormError message={error} />
      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-separator-border pt-3">
        {dirty && <span className="text-caption-1-regular text-text-tertiary">{t("editor.unsaved")}</span>}
        <Button variant="secondary" leadingIcon={RiSave3Line} disabled={!dirty || saving} onClick={onSave}>
          {saving ? t("common.saving") : t("editor.master.save")}
        </Button>
      </div>
    </div>
  );
}
