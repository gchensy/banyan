"use client";

import { RiArrowRightLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, ApiError, errorMessage } from "@/lib/api";
import { parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, OTHER_PLATFORM, platformName, type Bookmark, type Platform } from "@/lib/queries";

import { METRIC_FIELDS, type MetricField } from "../analytics/numbers";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";

export const MAX_EXCERPT = 2000;

type Numbers = Record<MetricField, string>;
const NO_NUMBERS: Numbers = { views: "", likes: "", comments: "", shares: "", saves: "" };

/**
 * Save someone else's post to learn from (docs/07 §8): the link, where and by whom, an excerpt (not
 * the whole post), the numbers as seen now, topics. The same link twice is refused with a pointer to
 * the bookmark already there.
 */
export function BookmarkForm({
  platforms,
  onClose,
  onOpen,
}: {
  platforms: Platform[];
  onClose: () => void;
  /** Open a bookmark (the one just saved, or the one that already had this link). */
  onOpen: (id: string) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [url, setUrl] = useState("");
  const [platform, setPlatform] = useState<string>(platforms[0]?.code ?? OTHER_PLATFORM);
  const [author, setAuthor] = useState("");
  const [title, setTitle] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [numbers, setNumbers] = useState<Numbers>(NO_NUMBERS);
  const [topics, setTopics] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<string | null>(null);
  const current = platforms.find((p) => p.code === platform);
  const label = (name: MetricField) => {
    const own = current?.metric_labels[name];
    return own ? (locale === "en" ? own.en : own.zh) : t(`metrics.field.${name}`);
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    const metrics = Object.fromEntries(
      METRIC_FIELDS.filter((name) => numbers[name].trim() !== "").map((name) => [name, Number(numbers[name])]),
    );
    if (Object.values(metrics).some((n) => !Number.isInteger(n) || n < 0)) {
      setError(t("errors.INVALID_METRICS"));
      return;
    }
    setBusy(true);
    setError(null);
    setExisting(null);
    try {
      const saved = await api<Bookmark>("/bookmarks", {
        method: "POST",
        body: {
          url: url.trim(),
          platform_code: platform,
          author: author.trim(),
          title: title.trim(),
          excerpt,
          metrics,
          hook: "",
          structure: "",
          takeaway: "",
          topics: parseTags(topics),
        },
      });
      await client.invalidateQueries({ queryKey: keys.bookmarksAll });
      notify(t("bookmarks.created"));
      onOpen(saved.id);
    } catch (err) {
      if (err instanceof ApiError && err.code === "BOOKMARK_EXISTS") {
        const id = (err.details as { bookmark_id?: unknown } | undefined)?.bookmark_id;
        setExisting(typeof id === "string" ? id : null);
      }
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} title={t("bookmarks.form.title")} description={t("bookmarks.form.description")} wide>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Input
          label={t("bookmarks.form.url")}
          type="url"
          inputMode="url"
          placeholder={t("common.urlPlaceholder")}
          value={url}
          onChange={setUrl}
          isRequired
          autoFocus
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label={t("fields.platform_code")}
            value={platform}
            onChange={setPlatform}
            options={[
              ...platforms.map((p) => ({ id: p.code, label: platformName(p, p.code, locale) })),
              { id: OTHER_PLATFORM, label: t("bookmarks.otherPlatform") },
            ]}
          />
          <Input label={t("bookmarks.form.author")} value={author} onChange={setAuthor} />
        </div>
        <Input label={t("fields.title")} value={title} onChange={setTitle} />
        <Textarea
          label={t("bookmarks.form.excerpt")}
          hint={t("bookmarks.form.excerptHint")}
          value={excerpt}
          onChange={setExcerpt}
          rows={4}
          autoResize
          maxRows={12}
          maxLength={MAX_EXCERPT}
          showCount
        />
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-body-medium text-text-primary">{t("bookmarks.form.metrics")}</legend>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {METRIC_FIELDS.map((name) => (
              <Input
                key={name}
                label={label(name)}
                type="number"
                inputMode="numeric"
                size="small"
                value={numbers[name]}
                onChange={(value) => setNumbers((previous) => ({ ...previous, [name]: value }))}
              />
            ))}
          </div>
          <span className="text-caption-1-regular text-text-tertiary">{t("bookmarks.form.metricsHint")}</span>
        </fieldset>
        <Input label={t("fields.topics")} hint={t("materials.tagsHint")} value={topics} onChange={setTopics} />
        <FormError message={error} />
        {existing && (
          <Button
            type="button"
            variant="secondary"
            size="small"
            trailingIcon={RiArrowRightLine}
            className="self-start"
            onClick={() => onOpen(existing)}
          >
            {t("bookmarks.openExisting")}
          </Button>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" disabled={busy || !url.trim()}>
            {busy ? t("common.saving") : t("bookmarks.form.submit")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
