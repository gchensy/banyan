"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Input } from "@/components/base/input/input";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import {
  CONTENT_TYPES,
  keys,
  platformName,
  useAccounts,
  type Content,
  type ContentType,
  type Idea,
  type Platform,
} from "@/lib/queries";

import { navigate } from "../link";
import { PlatformMark } from "../platform-mark";
import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { contentTypeLabel } from "./labels";

/**
 * New content: a post type, a working title and the platforms to adapt it for (docs/09 §2,
 * `POST /contents`). Each platform starts as an `empty` variant; the editor opens next.
 *
 * Given an idea, it turns that idea into content instead (`POST /ideas/{id}/to-content`, docs/07 §7):
 * the idea's title, note and topics become the master draft, so only the type and platforms are asked.
 */
export function CreateContent({
  platforms,
  idea,
  onClose,
}: {
  platforms: Platform[];
  idea?: Pick<Idea, "id" | "title">;
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const accounts = useAccounts();
  const [type, setType] = useState<ContentType>("dynamic");
  const [title, setTitle] = useState("");
  // Platforms ticked by hand; until then, the default for the chosen type.
  const [chosen, setChosen] = useState<Set<string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const supporting = platforms.filter((p) => p.content_types[type]);
  // By default the platforms the person has an account on, or every one that takes the type.
  const withAccount = supporting.filter((p) => accounts.data?.some((a) => a.platform_code === p.code && a.status !== "disabled"));
  const defaults = new Set((withAccount.length ? withAccount : supporting).map((p) => p.code));
  const selected = new Set([...(chosen ?? defaults)].filter((code) => supporting.some((p) => p.code === code)));

  function toggle(code: string, on: boolean) {
    const next = new Set(selected);
    if (on) next.add(code);
    else next.delete(code);
    setChosen(next);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const codes = supporting.filter((p) => selected.has(p.code)).map((p) => p.code);
      const content = idea
        ? await api<Content>(`/ideas/${encodeURIComponent(idea.id)}/to-content`, {
            method: "POST",
            body: { content_type: type, platforms: codes },
          })
        : await api<Content>("/contents", {
            method: "POST",
            body: { content_type: type, title: title.trim(), summary: "", body_md: "", platforms: codes },
          });
      if (idea) {
        void client.invalidateQueries({ queryKey: keys.ideasAll });
        void client.invalidateQueries({ queryKey: keys.calendarAll });
      }
      client.setQueryData(keys.content(content.id), content);
      await client.invalidateQueries({ queryKey: keys.contentsAll });
      onClose();
      navigate(`/contents/${content.id}`);
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal
      isOpen
      onClose={onClose}
      title={idea ? t("ideas.toContent.title") : t("contents.create.title")}
      description={idea ? t("ideas.toContent.description", { title: idea.title }) : t("contents.create.description")}
    >
      <form onSubmit={submit} className="flex flex-col gap-5">
        <div className="flex flex-col gap-1.5">
          <span className="text-body-medium text-text-primary">{t("contents.create.type")}</span>
          <SegmentedControl
            aria-label={t("contents.create.type")}
            selectedKeys={[type]}
            onSelectionChange={(keys) => {
              const [key] = [...keys];
              if (key) setType(key as ContentType);
            }}
            className="self-start"
          >
            {CONTENT_TYPES.map((id) => (
              <SegmentedControlItem key={id} id={id}>
                {t(contentTypeLabel(id))}
              </SegmentedControlItem>
            ))}
          </SegmentedControl>
          <span className="text-caption-1-regular text-text-tertiary">{t(`contents.create.typeHint.${type}`)}</span>
        </div>
        {!idea && (
          <Input
            label={t("fields.title")}
            value={title}
            onChange={setTitle}
            placeholder={t("contents.create.titlePlaceholder")}
            autoFocus
          />
        )}
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1.5 text-body-medium text-text-primary">{t("contents.create.platforms")}</legend>
          {platforms.map((p) => {
            const takes = Boolean(p.content_types[type]);
            return (
              <Checkbox
                key={p.code}
                isSelected={takes && selected.has(p.code)}
                isDisabled={!takes}
                onChange={(on) => toggle(p.code, on)}
              >
                <span className="flex items-center gap-2">
                  <PlatformMark code={p.code} platform={p} size="sm" />
                  {platformName(p, p.code, locale)}
                  {!takes && (
                    <span className="text-caption-1-regular text-text-tertiary">
                      {t("contents.create.unsupported", { type: t(contentTypeLabel(type)) })}
                    </span>
                  )}
                </span>
              </Checkbox>
            );
          })}
          <span className="text-caption-1-regular text-text-tertiary">{t("contents.create.platformsHint")}</span>
        </fieldset>
        <FormError message={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" disabled={busy}>
            {busy ? t("common.saving") : t("contents.create.submit")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
