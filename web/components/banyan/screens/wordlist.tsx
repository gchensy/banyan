"use client";

import { RiInformationLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { Textarea } from "@/components/base/textarea/textarea";
import { api, errorMessage, type Schemas } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, useWordlist, WORDLISTS, type WordlistName } from "@/lib/queries";
import { cx } from "@/utils/cx";

import { PageHeader, Panel } from "../page";
import { FormError } from "../ui/form-error";
import { useNotice } from "../ui/notice";
import { ErrorState, Skeleton } from "../ui/states";

/** The service's limits (services/wordlists.py), checked here only to say so before saving. */
const MAX_TERMS = 2000;
const MAX_TERM_LENGTH = 100;

interface Analysis {
  /** Trimmed, non-empty, first spelling of each term ignoring case: what the server will keep. */
  terms: string[];
  duplicates: number;
  /** 1-based line number and length of the first term that is too long. */
  tooLong: { line: number; length: number } | null;
}

/** One term per line, cleaned the way the server cleans it, so the count is what will be saved. */
function analyse(text: string): Analysis {
  const seen = new Set<string>();
  const terms: string[] = [];
  let duplicates = 0;
  let tooLong: Analysis["tooLong"] = null;
  text.split("\n").forEach((raw, index) => {
    const term = raw.trim();
    if (!term) return;
    // Python's len() counts code points, as Array.from does.
    const length = Array.from(term).length;
    if (length > MAX_TERM_LENGTH && !tooLong) tooLong = { line: index + 1, length };
    const key = term.toLowerCase();
    if (seen.has(key)) {
      duplicates += 1;
      return;
    }
    seen.add(key);
    terms.push(term);
  });
  return { terms, duplicates, tooLong };
}

/**
 * `/settings/wordlist`: the sensitive-word and commercial-marker lists that validation looks for
 * (docs/05 §3). A hit is a hint in the editor's checks, never a block, and the text is never changed.
 */
export function WordlistScreen() {
  const { t } = useI18n();
  return (
    <>
      <PageHeader title={t("wordlist.title")} subtitle={t("wordlist.subtitle")} />
      <p className="flex items-start gap-2 rounded-2xl bg-status-blue-background px-4 py-3 text-body-2-medium text-status-blue-text">
        <RiInformationLine className="mt-px size-4 shrink-0" aria-hidden />
        {t("wordlist.hintsOnly")}
      </p>
      <div className="grid items-start gap-4 lg:grid-cols-2">
        {WORDLISTS.map((name) => (
          <WordlistEditor key={name} name={name} />
        ))}
      </div>
    </>
  );
}

function WordlistEditor({ name }: { name: WordlistName }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const list = useWordlist(name);
  // null: showing what is saved; a string: the person's unsaved edit.
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const saved = list.data?.terms;
  const text = draft ?? saved?.join("\n") ?? "";
  const analysis = useMemo(() => analyse(text), [text]);
  const dirty = draft !== null && JSON.stringify(analysis.terms) !== JSON.stringify(saved ?? []);
  const over = analysis.terms.length > MAX_TERMS;
  const problem = analysis.tooLong
    ? t("wordlist.tooLong", { line: analysis.tooLong.line, length: analysis.tooLong.length, max: MAX_TERM_LENGTH })
    : over
      ? t("wordlist.tooMany", { max: MAX_TERMS })
      : null;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const result = await api<Schemas["WordlistOut"]>(`/wordlists/${name}`, {
        method: "PUT",
        body: { terms: analysis.terms },
      });
      client.setQueryData(keys.wordlist(name), result);
      setDraft(null);
      notify(t("wordlist.saved", { count: result.terms.length }));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel title={t(`wordlist.lists.${name}.title`)}>
      <p className="-mt-1 text-body-2-regular text-text-secondary">{t(`wordlist.lists.${name}.description`)}</p>
      {list.isPending ? (
        <Skeleton className="h-[320px]" />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <>
          <Textarea
            aria-label={t(`wordlist.lists.${name}.title`)}
            placeholder={t(`wordlist.lists.${name}.placeholder`)}
            value={text}
            onChange={setDraft}
            rows={14}
            isInvalid={problem !== null}
            spellCheck="false"
          />
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1 text-caption-1-medium" aria-live="polite">
            <span className={cx(over ? "text-text-error-primary" : "text-text-tertiary")}>
              {t("wordlist.count", { count: analysis.terms.length, max: MAX_TERMS })}
            </span>
            <span className="text-text-tertiary">
              {analysis.duplicates > 0
                ? t("wordlist.duplicates", { count: analysis.duplicates })
                : t("wordlist.rules", { max: MAX_TERM_LENGTH })}
            </span>
          </div>
          <FormError message={problem ?? error} />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="small" disabled={draft === null || busy} onClick={() => setDraft(null)}>
              {t("wordlist.discard")}
            </Button>
            <Button size="small" disabled={!dirty || problem !== null || busy} onClick={() => void save()}>
              {busy ? t("common.saving") : t("common.save")}
            </Button>
          </div>
        </>
      )}
    </Panel>
  );
}
