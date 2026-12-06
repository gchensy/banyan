import type { ComponentProps } from "react";

import type { Chip } from "@/components/base/badges/chip";
import { ApiError, errorMessage } from "@/lib/api";
import type { MessageKey } from "@/lib/i18n/messages";
import { WEBHOOK_EVENTS, WEBHOOK_TEST_EVENT, type WebhookDeliveryEvent } from "@/lib/queries";

export const MAX_WEBHOOK_NAME = 120;
export const MAX_WEBHOOK_URL = 1000;
export const MIN_WEBHOOK_SECRET = 16;
export const MAX_WEBHOOK_SECRET = 256;

type ChipColor = NonNullable<ComponentProps<typeof Chip>["color"]>;

export interface WebhookEventMeta {
  label: MessageKey;
  description: MessageKey;
  color: ChipColor;
}

/** Display metadata for every canonical subscription event plus the reserved `webhook.test` event. */
export const WEBHOOK_EVENT_META: Record<WebhookDeliveryEvent, WebhookEventMeta> = {
  "publish.ready": {
    label: "webhooks.events.publish.ready",
    description: "webhooks.eventDescriptions.publish.ready",
    color: "blue",
  },
  "publish.success": {
    label: "webhooks.events.publish.success",
    description: "webhooks.eventDescriptions.publish.success",
    color: "lime",
  },
  "publish.failed": {
    label: "webhooks.events.publish.failed",
    description: "webhooks.eventDescriptions.publish.failed",
    color: "rose",
  },
  "publish.unknown": {
    label: "webhooks.events.publish.unknown",
    description: "webhooks.eventDescriptions.publish.unknown",
    color: "orange",
  },
  "account.expired": {
    label: "webhooks.events.account.expired",
    description: "webhooks.eventDescriptions.account.expired",
    color: "yellow",
  },
  "metrics.collected": {
    label: "webhooks.events.metrics.collected",
    description: "webhooks.eventDescriptions.metrics.collected",
    color: "cyan",
  },
  "report.generated": {
    label: "webhooks.events.report.generated",
    description: "webhooks.eventDescriptions.report.generated",
    color: "purple",
  },
  "webhook.test": {
    label: "webhooks.events.webhook.test",
    description: "webhooks.eventDescriptions.webhook.test",
    color: "soft",
  },
};

export const WEBHOOK_ALL_DELIVERY_EVENTS: readonly WebhookDeliveryEvent[] = [...WEBHOOK_EVENTS, WEBHOOK_TEST_EVENT];

export function webhookEventMeta(event: string): WebhookEventMeta | null {
  return Object.prototype.hasOwnProperty.call(WEBHOOK_EVENT_META, event)
    ? WEBHOOK_EVENT_META[event as WebhookDeliveryEvent]
    : null;
}

export interface SigningHeaderInfo {
  name: string;
  description: MessageKey;
}

/** Outbound request headers sent on every signed webhook attempt (docs/09 §6). */
export const WEBHOOK_SIGNING_HEADERS: readonly SigningHeaderInfo[] = [
  { name: "X-Banyan-Event", description: "webhooks.signing.headers.event" },
  { name: "X-Banyan-Delivery", description: "webhooks.signing.headers.delivery" },
  { name: "X-Banyan-Timestamp", description: "webhooks.signing.headers.timestamp" },
  { name: "X-Banyan-Signature", description: "webhooks.signing.headers.signature" },
];

/** Canonical HMAC-SHA256 signing formula (backend/banyan/webhooks_net.py). */
export const HMAC_SIGNATURE_FORMULA = 'sha256=HMAC-SHA256(secret, f"{timestamp}." + raw_body_bytes)';

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string;

/**
 * Translate webhook API errors cleanly. The global `VALIDATION_FAILED` message is specific to
 * unapproved publish variants, whereas `services/webhooks.py` raises it for an invalid webhook name.
 */
export function webhookErrorMessage(error: unknown, t: Translate): string {
  if (error instanceof ApiError && error.code === "VALIDATION_FAILED") {
    return t("webhooks.errors.invalidName");
  }
  return errorMessage(error, t);
}
