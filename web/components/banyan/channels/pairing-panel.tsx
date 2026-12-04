"use client";

import { RiAlertLine, RiCheckboxCircleLine, RiInformationLine, RiLoader4Line, RiRefreshLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/base/buttons/button";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, formatDuration } from "@/lib/format";
import { useI18n } from "@/lib/i18n/provider";
import { keys, useChannel, type Channel, type Pairing } from "@/lib/queries";

import { CopyButton } from "../publish/copy-button";
import { FormError } from "../ui/form-error";

/**
 * Displays a browser-extension channel's Banyan URL and one-time 15-minute pairing code, with copy
 * actions, live countdown, regenerate button, and live connection detection (docs/05 §5.2, docs/10 §4).
 * Polling runs only while this panel is mounted, the code has not expired, and the extension has not
 * yet completed the new pairing.
 */
export function PairingPanel({
  channel,
  initialPairing = null,
  autoGenerate = false,
  onPaired,
}: {
  channel: Channel;
  initialPairing?: Pairing | null;
  autoGenerate?: boolean;
  onPaired?: (channel: Channel) => void;
}) {
  const { t, locale } = useI18n();
  const client = useQueryClient();
  const [initialPairedAt] = useState<string | null>(() => channel.paired_at ?? null);
  const [pairing, setPairing] = useState<Pairing | null>(initialPairing);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [connectedChannel, setConnectedChannel] = useState<Channel | null>(null);
  const generatedOnce = useRef(false);

  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const expiresMs = pairing ? new Date(pairing.expires_at).getTime() : 0;
  const remainingSec = pairing ? Math.max(0, Math.ceil((expiresMs - now) / 1000)) : 0;
  const expired = Boolean(pairing && remainingSec <= 0);

  const live = useChannel(channel.id, {
    poll: Boolean(pairing && !expired && !connectedChannel),
  });

  useEffect(() => {
    const polled = live.data;
    if (!polled || connectedChannel) return;
    if (polled.paired_at && polled.paired_at !== initialPairedAt) {
      setConnectedChannel(polled);
      void client.invalidateQueries({ queryKey: keys.channels });
      void client.invalidateQueries({ queryKey: keys.accountChannelsAll });
      onPaired?.(polled);
    }
  }, [live.data, connectedChannel, initialPairedAt, client, onPaired]);

  // Tick the countdown only while an unexpired code is waiting to be paired.
  useEffect(() => {
    if (!pairing || expired || connectedChannel) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [pairing, expired, connectedChannel]);

  const generate = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      const next = await api<Pairing>(`/channels/${encodeURIComponent(channel.id)}/pairing-code`, {
        method: "POST",
        body: {},
      });
      setPairing(next);
      setNow(Date.now());
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setBusy(false);
    }
  }, [channel.id, t]);

  useEffect(() => {
    if (!autoGenerate || initialPairing || generatedOnce.current) return;
    generatedOnce.current = true;
    void generate();
  }, [autoGenerate, initialPairing, generate]);

  return (
    <div className="flex flex-col gap-4">
      {connectedChannel ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl bg-status-lime-background px-3 py-2.5 text-body-medium text-status-lime-text"
        >
          <RiCheckboxCircleLine className="size-5 shrink-0" aria-hidden />
          <span>
            {connectedChannel.extension_version
              ? t("channels.pairing.connectedVersion", { version: connectedChannel.extension_version })
              : t("channels.pairing.connected")}
          </span>
        </div>
      ) : (
        initialPairedAt && (
          <p className="flex items-start gap-2 rounded-xl bg-status-blue-background px-3 py-2.5 text-body-2-regular text-status-blue-text">
            <RiInformationLine className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>{t("channels.pairing.existingSafe")}</span>
          </p>
        )
      )}

      <div className="flex flex-col gap-1.5">
        <span className="text-body-medium text-text-primary">{t("channels.pairing.serverUrl")}</span>
        <div className="flex flex-wrap items-center gap-2">
          <code
            className="min-w-0 flex-1 rounded-xl bg-background-tertiary-default px-3 py-2 font-mono text-body-2-regular break-all text-text-primary select-all"
            dir="ltr"
          >
            {origin}
          </code>
          <CopyButton text={origin} label={t("channels.pairing.copyUrl")} disabled={!origin} />
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-body-medium text-text-primary">{t("channels.pairing.codeLabel")}</span>
          {!connectedChannel && (
            <Button
              variant="secondary"
              size="small"
              leadingIcon={RiRefreshLine}
              disabled={busy}
              onClick={() => void generate()}
            >
              {busy ? t("channels.pairing.regenerating") : t("channels.pairing.regenerate")}
            </Button>
          )}
        </div>

        {busy && !pairing ? (
          <p className="flex items-center gap-2 rounded-xl bg-background-tertiary-default px-3 py-3 text-body-2-regular text-text-secondary">
            <RiLoader4Line className="size-4 animate-spin" aria-hidden />
            {t("channels.pairing.generating")}
          </p>
        ) : pairing ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <code
                className="min-w-0 flex-1 rounded-xl bg-background-tertiary-default px-4 py-3 text-center font-mono text-title-2-semibold tracking-wider text-text-primary select-all"
                dir="ltr"
              >
                {pairing.code}
              </code>
              <CopyButton text={pairing.code} label={t("channels.pairing.copyCode")} disabled={expired} />
            </div>
            {!connectedChannel && (
              expired ? (
                <p
                  role="alert"
                  className="flex items-start gap-2 rounded-xl bg-status-orange-background px-3 py-2 text-body-2-medium text-status-orange-text"
                >
                  <RiAlertLine className="mt-0.5 size-4 shrink-0" aria-hidden />
                  <span>{t("channels.pairing.expired")}</span>
                </p>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-2 text-caption-1-regular text-text-secondary">
                  <span>{t("channels.pairing.onceHint", { time: formatDateTime(pairing.expires_at, locale) })}</span>
                  <span className="font-mono tabular-nums text-text-primary">
                    {t("channels.pairing.countdown", { remaining: formatDuration(remainingSec) })}
                  </span>
                </div>
              )
            )}
          </>
        ) : null}
      </div>

      {!connectedChannel && pairing && !expired && (
        <p className="flex items-center gap-2 text-body-2-regular text-text-secondary">
          <RiLoader4Line className="size-4 animate-spin text-foreground-icon-secondary" aria-hidden />
          {t("channels.pairing.waiting")}
        </p>
      )}

      <FormError message={error} />

      <div className="flex flex-col gap-1.5 rounded-2xl bg-background-secondary-default p-3.5 dark:bg-background-tertiary-default">
        <h3 className="text-body-medium text-text-primary">{t("channels.pairing.stepsTitle")}</h3>
        <ol className="flex list-decimal flex-col gap-1 ps-5 text-body-2-regular text-text-secondary">
          <li>{t("channels.pairing.step1")}</li>
          <li>{t("channels.pairing.step2")}</li>
          <li>{t("channels.pairing.step3")}</li>
        </ol>
      </div>
    </div>
  );
}
