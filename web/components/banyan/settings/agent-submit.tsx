"use client";

import { useI18n } from "@/lib/i18n/provider";
import { platformName, usePlatforms, type Platform } from "@/lib/queries";

/**
 * What `allow_agent_submit` means, in plain words (docs/08 §4, docs/11 §3): with it on, a token that
 * has `publish` may submit a `ready` target on a low- or medium-risk platform; on a high-risk one it
 * never may. The platforms are named from the registry, so the sentence follows its risk levels.
 */
export function AgentSubmitExplainer() {
  const { t, locale } = useI18n();
  const platforms = usePlatforms();
  const names = (levels: Platform["risk_level"][]) =>
    (platforms.data ?? [])
      .filter((p) => levels.includes(p.risk_level))
      .map((p) => platformName(p, p.code, locale))
      .join(t("common.listSeparator"));
  const allowed = names(["low", "medium"]);
  const never = names(["high"]);
  return (
    <div className="flex flex-col gap-1.5 text-body-2-regular text-text-secondary">
      <p>{allowed ? t("tokens.agentSubmit.allowed", { platforms: allowed }) : t("tokens.agentSubmit.allowedGeneric")}</p>
      <p>{never ? t("tokens.agentSubmit.never", { platforms: never }) : t("tokens.agentSubmit.neverGeneric")}</p>
      <p className="text-text-tertiary">{t("tokens.agentSubmit.risk")}</p>
    </div>
  );
}
