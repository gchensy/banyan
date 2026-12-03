"use client";

import { parseDate, type CalendarDate } from "@internationalized/date";
import { RiDeleteBinLine, RiDownloadLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Chip } from "@/components/base/badges/chip";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { DatePicker } from "@/components/base/date-picker/date-picker";
import { Input } from "@/components/base/input/input";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, errorMessage, materialFileUrl } from "@/lib/api";
import { formatDate, formatDay, parseTags } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, LICENSES, type License, type Material } from "@/lib/queries";

import { ConfirmDelete } from "../ui/confirm";
import { Drawer } from "../ui/drawer";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";
import { isTextKind, KIND_ICON, kindLabel, licenseLabel, licenseWarning } from "./kinds";
import { materialMeta } from "./material-card";

interface Draft {
  title: string;
  body: string;
  tags: string;
  license: License;
  expires: string | null;
  sourceUrl: string;
}

function draftOf(material: Material): Draft {
  return {
    title: material.title,
    body: material.body ?? "",
    tags: material.tags.join(", "),
    license: material.license,
    expires: material.license_expires_on,
    sourceUrl: material.source_url ?? "",
  };
}

/** Only what changed goes to PATCH, so an untouched field is never rewritten (docs/09 §2). */
function changes(material: Material, draft: Draft): Record<string, unknown> {
  const before = draftOf(material);
  const out: Record<string, unknown> = {};
  // The backend keeps the old title when given an empty one, so an emptied field is not sent.
  if (draft.title.trim() && draft.title.trim() !== before.title) out.title = draft.title.trim();
  if (isTextKind(material.kind) && draft.body !== before.body) out.body = draft.body;
  const tags = parseTags(draft.tags);
  if (tags.join("\n") !== material.tags.join("\n")) out.tags = tags;
  if (draft.license !== before.license) out.license = draft.license;
  // Only licensed material has an expiry; switching away clears it on the server.
  if (draft.license === "licensed" && draft.expires !== before.expires) out.license_expires_on = draft.expires;
  if (draft.sourceUrl.trim() !== before.sourceUrl) out.source_url = draft.sourceUrl.trim();
  return out;
}

function Preview({ material }: { material: Material }) {
  const { t } = useI18n();
  const Icon = KIND_ICON[material.kind];
  const src = materialFileUrl(material.id);
  const frame = "flex w-full items-center justify-center overflow-hidden rounded-2xl bg-background-tertiary-default";
  if (material.kind === "image" && material.has_file) {
    return (
      <div className={frame}>
        <img src={src} alt={material.title} className="max-h-[360px] w-auto max-w-full object-contain" />
      </div>
    );
  }
  if (material.kind === "video" && material.has_file) {
    return (
      <div className={frame}>
        <video src={src} controls preload="metadata" className="max-h-[360px] w-full">
          {t("materials.noPreview")}
        </video>
      </div>
    );
  }
  if (material.kind === "audio" && material.has_file) {
    return <audio src={src} controls preload="metadata" className="w-full" />;
  }
  if (isTextKind(material.kind)) return null; // The body is edited below.
  return (
    <div className={`${frame} h-[140px] flex-col gap-2`}>
      <Icon className="size-10 text-foreground-icon-tertiary" aria-hidden />
      <span className="text-caption-1-regular text-text-tertiary">{material.mime ?? t("materials.noPreview")}</span>
    </div>
  );
}

/** Detail and edit for one material: preview, facts, title, tags, licence, source; delete. */
export function MaterialDrawer({
  material,
  onClose,
  onChange,
}: {
  material: Material;
  onClose: () => void;
  onChange: (material: Material) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [draft, setDraft] = useState<Draft>(() => draftOf(material));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const set = <K extends keyof Draft>(name: K) => (value: Draft[K]) => setDraft((d) => ({ ...d, [name]: value }));

  const pending = changes(material, draft);
  const dirty = Object.keys(pending).length > 0;
  const warning = licenseWarning(material);
  const meta = materialMeta(material);
  const formId = `material-${material.id}`;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!dirty) return;
    if (isTextKind(material.kind) && !draft.body.trim()) {
      setError(t("errors.EMPTY_BODY"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api<Material>(`/materials/${material.id}`, { method: "PATCH", body: pending });
      onChange(updated);
      setDraft(draftOf(updated));
      await client.invalidateQueries({ queryKey: keys.materialsAll });
      notify(t("materials.saved"));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer
      isOpen
      onClose={onClose}
      title={material.title || t("materials.untitled")}
      footer={
        <>
          <Button
            variant="ghost"
            size="small"
            leadingIcon={RiDeleteBinLine}
            className="me-auto text-text-destructive"
            onClick={() => setDeleting(true)}
          >
            {t("common.delete")}
          </Button>
          {material.has_file && (
            <ButtonLink variant="secondary" size="small" leadingIcon={RiDownloadLine} href={materialFileUrl(material.id)} download>
              {t("materials.download")}
            </ButtonLink>
          )}
          <Button type="submit" form={formId} size="small" disabled={busy || !dirty}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <Preview material={material} />
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-body-2-regular">
        <dt className="text-text-tertiary">{t("fields.kind")}</dt>
        <dd className="text-text-primary">{t(kindLabel(material.kind))}</dd>
        {meta && (
          <>
            <dt className="text-text-tertiary">{t("materials.facts")}</dt>
            <dd className="text-text-primary tabular-nums">{meta}</dd>
          </>
        )}
        {material.mime && (
          <>
            <dt className="text-text-tertiary">{t("materials.mime")}</dt>
            <dd className="truncate font-mono text-caption-1-regular text-text-secondary">{material.mime}</dd>
          </>
        )}
        <dt className="text-text-tertiary">{t("materials.added")}</dt>
        <dd className="text-text-primary">{formatDate(material.created_at, locale)}</dd>
        {material.sha256 && (
          <>
            <dt className="text-text-tertiary">{t("materials.sha256")}</dt>
            <dd className="truncate font-mono text-caption-1-regular text-text-secondary" title={material.sha256}>
              {material.sha256.slice(0, 16)}…
            </dd>
          </>
        )}
        {warning && material.license_expires_on && (
          <>
            <dt className="text-text-tertiary">{t("fields.license")}</dt>
            <dd>
              <Chip variant="caption" color={warning === "expired" ? "rose" : "yellow"}>
                {t(warning === "expired" ? "materials.expiredOn" : "materials.expiresOn", {
                  date: formatDay(material.license_expires_on, locale),
                })}
              </Chip>
            </dd>
          </>
        )}
      </dl>

      <form id={formId} className="flex flex-col gap-4" onSubmit={save} noValidate>
        <Input label={t("fields.title")} value={draft.title} onChange={set("title")} maxLength={200} />
        {isTextKind(material.kind) && (
          <Textarea
            label={t("fields.body")}
            hint={material.kind === "tagset" ? t("materials.text.tagsetHint") : material.kind === "template" ? t("materials.text.templateHint") : undefined}
            value={draft.body}
            onChange={set("body")}
            rows={6}
            autoResize
            maxRows={16}
            maxLength={100_000}
          />
        )}
        <Input
          label={t("fields.tags")}
          hint={t("materials.tagsHint")}
          placeholder={t("materials.tagsPlaceholder")}
          value={draft.tags}
          onChange={set("tags")}
        />
        <SelectField
          label={t("fields.license")}
          value={draft.license}
          onChange={(value) => set("license")(value as License)}
          options={LICENSES.map((id) => ({ id, label: t(licenseLabel(id)) }))}
          hint={t("materials.licenseHint")}
        />
        {draft.license === "licensed" && (
          <div className="flex flex-col gap-1.5">
            <span className="text-body-medium text-text-primary">{t("fields.license_expires_on")}</span>
            <div className="flex flex-wrap items-center gap-2">
              <DatePicker
                aria-label={t("fields.license_expires_on")}
                value={draft.expires ? safeParse(draft.expires) : null}
                onChange={(value: CalendarDate | null) => set("expires")(value ? value.toString() : null)}
              />
              {draft.expires && (
                <Button variant="ghost" size="small" onClick={() => set("expires")(null)}>
                  {t("materials.noExpiry")}
                </Button>
              )}
            </div>
          </div>
        )}
        <Input
          label={t("fields.source_url")}
          type="url"
          value={draft.sourceUrl}
          onChange={set("sourceUrl")}
          maxLength={500}
        />
        <FormError message={error} />
      </form>

      <ConfirmDelete
        isOpen={deleting}
        onClose={() => setDeleting(false)}
        title={t("materials.deleteTitle", { name: material.title || t("materials.untitled") })}
        description={t("materials.deleteBody")}
        confirmLabel={t("common.delete")}
        onConfirm={async () => {
          await api(`/materials/${material.id}`, { method: "DELETE" });
          await client.invalidateQueries({ queryKey: keys.materialsAll });
          notify(t("materials.deleted"));
          onClose();
        }}
      />
    </Drawer>
  );
}

function safeParse(day: string): CalendarDate | null {
  try {
    return parseDate(day);
  } catch {
    return null;
  }
}
