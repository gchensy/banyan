"use client";

import {
  RiAlertLine,
  RiCodeSSlashLine,
  RiFileCopyLine,
  RiLinkUnlinkM,
  RiPuzzleLine,
  RiTerminalBoxLine,
  RiWifiOffLine,
} from "@remixicon/react";
import type { ComponentType } from "react";

import { Chip } from "@/components/base/badges/chip";
import { StatusDot } from "@/components/base/badges/status-dot";
import type { MessageKey } from "@/lib/i18n/messages";
import { useI18n } from "@/lib/i18n/provider";
import type { Channel, ChannelKind } from "@/lib/queries";

type IconComponent = ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;
type ChipColor = "orange" | "lime" | "rose" | "yellow" | "cyan" | "blue" | "purple" | "neutral" | "gray" | "soft";

export const CHANNEL_KIND: Record<ChannelKind, { label: MessageKey; color: ChipColor; icon: IconComponent }> = {
  manual: { label: "channels.kind.manual", color: "soft", icon: RiFileCopyLine },
  extension: { label: "channels.kind.extension", color: "purple", icon: RiPuzzleLine },
  mcp: { label: "channels.kind.mcp", color: "cyan", icon: RiTerminalBoxLine },
  api: { label: "channels.kind.api", color: "blue", icon: RiCodeSSlashLine },
};

type Translate = ReturnType<typeof useI18n>["t"];

/** Localized display name: the built-in manual channel is translated instead of showing its DB seed text. */
export function channelDisplayName(channel: Pick<Channel, "built_in" | "kind" | "name">, t: Translate): string {
  return channel.built_in && channel.kind === "manual" ? t("channels.manualName") : channel.name;
}

export function ChannelKindChip({ kind }: { kind: ChannelKind }) {
  const { t } = useI18n();
  const meta = CHANNEL_KIND[kind];
  return (
    <Chip variant="caption" color={meta.color}>
      {t(meta.label)}
    </Chip>
  );
}

export function ChannelScopeChip({ channel }: { channel: Pick<Channel, "built_in" | "is_shared"> }) {
  const { t } = useI18n();
  if (channel.built_in) {
    return (
      <Chip variant="caption" color="soft">
        {t("channels.scope.builtIn")}
      </Chip>
    );
  }
  return (
    <Chip variant="caption" color={channel.is_shared ? "blue" : "soft"}>
      {t(channel.is_shared ? "channels.scope.shared" : "channels.scope.personal")}
    </Chip>
  );
}

/** Health indicator combining both shape/icon and text so status never depends on color alone (docs/10 §9). */
export function ChannelHealthChip({ channel }: { channel: Pick<Channel, "built_in" | "kind" | "paired_at" | "health_status"> }) {
  const { t } = useI18n();
  if (channel.built_in && channel.kind === "manual") {
    return (
      <Chip variant="caption" color="lime" className="gap-1.5">
        <StatusDot color="green" />
        {t("channels.health.always")}
      </Chip>
    );
  }
  if (channel.kind === "extension" && !channel.paired_at) {
    return (
      <Chip variant="caption" color="yellow" className="gap-1">
        <RiLinkUnlinkM className="size-3.5" aria-hidden />
        {t("channels.health.unpaired")}
      </Chip>
    );
  }
  if (channel.health_status === "ok") {
    return (
      <Chip variant="caption" color="lime" className="gap-1.5">
        <StatusDot color="green" />
        {t("channels.health.ok")}
      </Chip>
    );
  }
  if (channel.health_status === "degraded") {
    return (
      <Chip variant="caption" color="yellow" className="gap-1">
        <RiAlertLine className="size-3.5" aria-hidden />
        {t("channels.health.degraded")}
      </Chip>
    );
  }
  if (channel.health_status === "down") {
    return (
      <Chip variant="caption" color="rose" className="gap-1">
        <RiWifiOffLine className="size-3.5" aria-hidden />
        {t("channels.health.down")}
      </Chip>
    );
  }
  return (
    <Chip variant="caption" color="neutral">
      {t("channels.health.unknown")}
    </Chip>
  );
}
