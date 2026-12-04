"use client";

import { RiDeleteBinLine, RiFileAddLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, errorMessage } from "@/lib/api";
import { parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { IDEA_STATUSES, keys, type Idea, type IdeaStatus } from "@/lib/queries";

import { ConfirmDelete } from "../ui/confirm";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { IDEA_STATUS } from "./labels";

interface Fields {
  title: string;
  note: string;
  topics: string;
  score: string;
  source_url: string;
  scheduled_for: string;
  status: IdeaStatus;
}

function initial(idea: Idea | null, status: IdeaStatus): Fields {
  return {
    title: idea?.title ?? "",
    note: idea?.note ?? "",
    topics: idea?.topics.join(", ") ?? "",
    score: idea?.score == null ? "" : String(idea.score),
    source_url: idea?.source_url ?? "",
    scheduled_for: idea?.scheduled_for ?? "",
    status: idea?.status ?? status,
  };
}

/** What the API takes: blanks become null, so a cleared score or date is cleared (docs/09 §2). */
function body(fields: Fields) {
  return {
    title: fields.title.trim(),
    note: fields.note,
    topics: parseTags(fields.topics),
    score: fields.score.trim() === "" ? null : Number(fields.score),
    source_url: fields.source_url.trim() || null,
    scheduled_for: fields.scheduled_for || null,
    status: fields.status,
  };
}

/**
 * Add an idea, or edit one (docs/07 §7): title, note, topics, a 0–100 score, the source and a
 * scheduled day. Editing sends only what changed. From here an idea can also become content.
 */
export function IdeaForm({
  idea,
  status = "inbox",
  onClose,
  onToContent,
}: {
  idea: Idea | null;
  /** The column a new idea starts in. */
  status?: IdeaStatus;
  onClose: () => void;
  onToContent?: (idea: Idea) => void;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [fields, setFields] = useState<Fields>(() => initial(idea, status));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const set = (name: keyof Fields) => (value: string) => setFields((previous) => ({ ...previous, [name]: value }));

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!fields.title.trim()) {
      setError(t("errors.EMPTY_TITLE"));
      return;
    }
    const score = fields.score.trim();
    if (score !== "" && !(Number.isInteger(Number(score)) && Number(score) >= 0 && Number(score) <= 100)) {
      setError(t("errors.INVALID_SCORE"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const next = body(fields);
      if (idea) {
        const before = body(initial(idea, idea.status));
        const changes = Object.fromEntries(
          Object.entries(next).filter(([name, value]) => JSON.stringify(value) !== JSON.stringify(before[name as keyof typeof before])),
        );
        if (Object.keys(changes).length) await api(`/ideas/${idea.id}`, { method: "PATCH", body: changes });
        notify(t("ideas.saved"));
      } else {
        await api("/ideas", { method: "POST", body: next });
        notify(t("ideas.created"));
      }
      await client.invalidateQueries({ queryKey: keys.ideasAll });
      void client.invalidateQueries({ queryKey: keys.calendarAll });
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} title={idea ? t("ideas.form.editTitle") : t("ideas.form.addTitle")} wide>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Input label={t("fields.title")} value={fields.title} onChange={set("title")} isRequired autoFocus={!idea} />
        <Textarea
          label={t("ideas.form.note")}
          hint={t("ideas.form.noteHint")}
          value={fields.note}
          onChange={set("note")}
          rows={4}
          autoResize
          maxRows={12}
        />
        <Input label={t("fields.topics")} hint={t("materials.tagsHint")} value={fields.topics} onChange={set("topics")} />
        <div className="grid gap-4 sm:grid-cols-3">
          <Input
            label={t("ideas.score")}
            hint={t("ideas.form.scoreHint")}
            type="number"
            inputMode="numeric"
            value={fields.score}
            onChange={set("score")}
          />
          <Input
            label={t("ideas.form.scheduledFor")}
            type="date"
            value={fields.scheduled_for}
            onChange={set("scheduled_for")}
          />
          <SelectField
            label={t("ideas.form.status")}
            value={fields.status}
            onChange={(value) => setFields((previous) => ({ ...previous, status: value as IdeaStatus }))}
            options={IDEA_STATUSES.map((id) => ({ id, label: t(IDEA_STATUS[id].label) }))}
          />
        </div>
        <Input
          label={t("fields.source_url")}
          type="url"
          inputMode="url"
          placeholder={t("common.urlPlaceholder")}
          value={fields.source_url}
          onChange={set("source_url")}
        />
        <FormError message={error} />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex gap-2">
            {idea && (
              <Button variant="secondary" type="button" leadingIcon={RiDeleteBinLine} onClick={() => setDeleting(true)}>
                {t("common.delete")}
              </Button>
            )}
            {idea && onToContent && (
              <Button variant="secondary" type="button" leadingIcon={RiFileAddLine} onClick={() => onToContent(idea)}>
                {t("ideas.toContent.button")}
              </Button>
            )}
          </div>
          <div className="flex gap-2">
            <Button variant="secondary" type="button" onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? t("common.saving") : idea ? t("common.save") : t("ideas.form.create")}
            </Button>
          </div>
        </div>
      </form>
      {idea && (
        <ConfirmDelete
          isOpen={deleting}
          onClose={() => setDeleting(false)}
          title={t("ideas.deleteTitle", { title: idea.title })}
          description={t("ideas.deleteBody")}
          confirmLabel={t("common.delete")}
          onConfirm={async () => {
            await api(`/ideas/${idea.id}`, { method: "DELETE" });
            await client.invalidateQueries({ queryKey: keys.ideasAll });
            void client.invalidateQueries({ queryKey: keys.calendarAll });
            notify(t("ideas.deleted"));
            onClose();
          }}
        />
      )}
    </Modal>
  );
}
