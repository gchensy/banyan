/**
 * Banyan extension popup UI controller.
 *
 * All visible strings come from `_locales/{en,zh_CN}/messages.json` via `chrome.i18n.getMessage`.
 * Requests optional host permission for the user's Banyan server origin inside the
 * form-submit user gesture before asking the background worker to call `/api/v1/extension/pair`.
 */

import { normalizeServerUrl } from "../api.js";
import type { ExtensionField } from "../fillers/types.js";
import type { PopupRequest, PopupResponse, PopupStateSnapshot } from "../protocol.js";
import {
  clearPendingPair,
  savePendingPair,
  type ConnectionStatus,
  type LocalTaskRecord,
  type LocalTaskState,
} from "../storage.js";
import type { TabOpenMode } from "../tab-policy.js";

function t(key: string, substitutions?: string | string[]): string {
  return chrome.i18n.getMessage(key, substitutions) || key;
}

function localizeDocument(): void {
  for (const el of document.querySelectorAll<HTMLElement>("[data-i18n]")) {
    const key = el.dataset.i18n;
    if (key) el.textContent = t(key);
  }
  for (const el of document.querySelectorAll<HTMLInputElement>("[data-i18n-placeholder]")) {
    const key = el.dataset.i18nPlaceholder;
    if (key) el.placeholder = t(key);
  }
  document.title = t("extName");
}

function send(request: PopupRequest): Promise<PopupResponse> {
  return chrome.runtime.sendMessage<PopupRequest, PopupResponse>(request);
}

function platformLabel(code: string): string {
  switch (code.toLowerCase()) {
    case "x":
      return t("platformX");
    case "bilibili":
      return t("platformBilibili");
    case "xiaohongshu":
      return t("platformXiaohongshu");
    case "zhihu":
      return t("platformZhihu");
    default:
      return code;
  }
}

function contentTypeLabel(type: string): string {
  switch (type.toLowerCase()) {
    case "dynamic":
      return t("contentTypeDynamic");
    case "article":
      return t("contentTypeArticle");
    case "video":
      return t("contentTypeVideo");
    default:
      return type;
  }
}

function fieldLabel(field: ExtensionField): string {
  switch (field) {
    case "title":
      return t("fieldTitle");
    case "body":
      return t("fieldBody");
    case "tags":
      return t("fieldTags");
    case "media":
      return t("fieldMedia");
    case "cover":
      return t("fieldCover");
  }
}

function taskStateMeta(state: LocalTaskState): { label: string; badgeClass: string } {
  switch (state) {
    case "pending_open":
      return { label: t("taskStatePendingOpen"), badgeClass: "badge-warn" };
    case "opening":
      return { label: t("taskStateOpening"), badgeClass: "badge-neutral" };
    case "filling":
      return { label: t("taskStateFilling"), badgeClass: "badge-neutral" };
    case "waiting_for_focus":
      return { label: t("taskStateWaitingFocus"), badgeClass: "badge-warn" };
    case "filled":
      return { label: t("taskStateFilled"), badgeClass: "badge-ok" };
    case "published":
      return { label: t("taskStatePublished"), badgeClass: "badge-ok" };
    case "failed":
      return { label: t("taskStateFailed"), badgeClass: "badge-error" };
  }
}

function formatTime(iso: string | null): string {
  if (!iso) return t("lastCheckedNever");
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return t("lastCheckedNever");
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function isSafeHttpUrl(raw: string | null): raw is string {
  if (!raw) return false;
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function renderStatusBadge(badge: HTMLElement, status: ConnectionStatus, paired: boolean): void {
  badge.className = "badge";
  if (!paired || status.state === "unpaired") {
    badge.classList.add("badge-neutral");
    badge.textContent = t("statusUnpaired");
  } else if (status.state === "connected") {
    badge.classList.add("badge-ok");
    badge.textContent = t("statusConnected");
  } else if (status.state === "unauthorized") {
    badge.classList.add("badge-warn");
    badge.textContent = t("statusUnauthorized");
  } else {
    badge.classList.add("badge-error");
    badge.textContent = t("statusError");
  }
}

function renderTaskItem(task: LocalTaskRecord, onRefresh: (state: PopupStateSnapshot) => void): HTMLLIElement {
  const li = document.createElement("li");
  li.className = "task-item";

  const top = document.createElement("div");
  top.className = "task-top";

  const platform = document.createElement("span");
  platform.className = "task-platform";
  platform.textContent = `${platformLabel(task.platform)} · ${contentTypeLabel(task.contentType)}`;

  const meta = taskStateMeta(task.state);
  const badge = document.createElement("span");
  badge.className = `badge ${meta.badgeClass}`;
  badge.textContent = meta.label;

  top.append(platform, badge);
  li.append(top);

  if (task.title) {
    const title = document.createElement("div");
    title.className = "task-title";
    title.textContent = task.title;
    li.append(title);
  }

  if (task.unfilled.length > 0 && task.state === "filled") {
    const hint = document.createElement("div");
    hint.className = "task-detail";
    hint.textContent = t("unfilledHint", [task.unfilled.map(fieldLabel).join(", ")]);
    li.append(hint);
  }

  if (task.error && task.state === "failed") {
    const err = document.createElement("div");
    err.className = "task-detail is-error";
    err.textContent = task.error;
    li.append(err);
  }

  const actions = document.createElement("div");
  actions.className = "task-actions";

  if (task.state === "pending_open") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary btn-small";
    btn.textContent = t("openPageButton");
    btn.addEventListener("click", () => {
      void send({ type: "open_pending_task", taskId: task.taskId }).then((res) => {
        if (res.ok) onRefresh(res.state);
      });
    });
    actions.append(btn);
  } else if (
    task.tabId != null &&
    (task.state === "filled" || task.state === "waiting_for_focus" || task.state === "filling")
  ) {
    const tabId = task.tabId;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary btn-small";
    btn.textContent = t("switchToTabButton");
    btn.addEventListener("click", () => {
      void send({ type: "focus_tab", tabId });
    });
    actions.append(btn);
  }

  if (task.state === "published" && isSafeHttpUrl(task.postUrl)) {
    const link = document.createElement("a");
    link.className = "task-link";
    link.href = task.postUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = t("viewPostLink");
    actions.append(link);
  }

  if (actions.childElementCount > 0) {
    li.append(actions);
  }

  return li;
}

function init(): void {
  localizeDocument();

  const statusBadge = document.getElementById("status-badge")!;
  const pairSection = document.getElementById("pair-section")!;
  const pairedSection = document.getElementById("paired-section")!;
  const pairForm = document.getElementById("pair-form") as HTMLFormElement;
  const serverUrlInput = document.getElementById("server-url") as HTMLInputElement;
  const pairingCodeInput = document.getElementById("pairing-code") as HTMLInputElement;
  const pairError = document.getElementById("pair-error")!;
  const pairSubmit = document.getElementById("pair-submit") as HTMLButtonElement;

  const channelName = document.getElementById("channel-name")!;
  const serverDisplay = document.getElementById("server-display")!;
  const lastChecked = document.getElementById("last-checked")!;
  const connectionError = document.getElementById("connection-error")!;
  const tabModeSelect = document.getElementById("tab-mode") as HTMLSelectElement;
  const checkNowBtn = document.getElementById("check-now") as HTMLButtonElement;
  const unpairBtn = document.getElementById("unpair") as HTMLButtonElement;
  const clearRecentBtn = document.getElementById("clear-recent") as HTMLButtonElement;
  const recentEmpty = document.getElementById("recent-empty")!;
  const recentList = document.getElementById("recent-list")!;

  function showPairError(msg: string | null): void {
    if (!msg) {
      pairError.hidden = true;
      pairError.textContent = "";
      return;
    }
    pairError.textContent = msg;
    pairError.hidden = false;
  }

  function formatPairError(err: { code?: string; error: string; retryAfter?: number }): string {
    if (err.code === "INVALID_PAIRING_CODE") {
      return t("errInvalidCode");
    }
    if (err.code === "TOO_MANY_ATTEMPTS") {
      return t("errTooManyAttempts", [String(err.retryAfter ?? 60)]);
    }
    if (err.code === "NETWORK_ERROR") {
      return t("errNetwork");
    }
    if (err.code === "PERMISSION_DENIED") {
      return t("errPermissionDenied");
    }
    return err.error;
  }

  function render(state: PopupStateSnapshot): void {
    const paired = state.config != null;
    renderStatusBadge(statusBadge, state.status, paired);
    pairSection.hidden = paired;
    pairedSection.hidden = !paired;

    if (!state.config) {
      if (state.lastPairError) {
        if (!serverUrlInput.value) {
          serverUrlInput.value = state.lastPairError.serverUrl;
        }
        showPairError(formatPairError(state.lastPairError));
      } else if (!serverUrlInput.value) {
        serverUrlInput.value = "http://127.0.0.1:8010";
      }
      return;
    }

    channelName.textContent = state.config.channelName;
    serverDisplay.textContent = state.config.serverUrl;
    lastChecked.textContent = formatTime(state.status.lastPollAt);
    tabModeSelect.value = state.config.tabOpenMode;

    if (state.status.state === "unauthorized") {
      connectionError.textContent = t("errUnauthorized");
      connectionError.hidden = false;
    } else if (state.status.state === "error" && state.status.lastError) {
      connectionError.textContent = state.status.lastError;
      connectionError.hidden = false;
    } else {
      connectionError.hidden = true;
      connectionError.textContent = "";
    }

    recentList.replaceChildren();
    if (state.recentTasks.length === 0) {
      recentEmpty.hidden = false;
      recentList.hidden = true;
      clearRecentBtn.hidden = true;
    } else {
      recentEmpty.hidden = true;
      recentList.hidden = false;
      clearRecentBtn.hidden = !state.recentTasks.some(
        (task) => task.state === "filled" || task.state === "published" || task.state === "failed",
      );
      for (const task of state.recentTasks) {
        recentList.append(renderTaskItem(task, render));
      }
    }
  }

  pairForm.addEventListener("submit", (event) => {
    event.preventDefault();
    showPairError(null);

    const rawUrl = serverUrlInput.value.trim();
    const rawCode = pairingCodeInput.value.trim();

    let normalized;
    try {
      normalized = normalizeServerUrl(rawUrl);
    } catch {
      showPairError(t("errInvalidUrl"));
      return;
    }
    if (!rawCode) {
      showPairError(t("errCodeRequired"));
      return;
    }

    pairSubmit.disabled = true;
    pairSubmit.textContent = t("pairingProgress");

    // Initiate both synchronously inside the form-submit user gesture:
    // 1) Stage the pairing intent in RAM-only session storage so if Chrome closes
    //    this popup while showing the native host-permission dialog, the service
    //    worker completes pairing automatically via `chrome.permissions.onAdded`.
    // 2) Request optional host permission for ONLY this Banyan server origin
    //    without awaiting anything first (preserving the user gesture).
    const stagePromise = savePendingPair({
      serverUrl: normalized.baseUrl,
      originPattern: normalized.originPattern,
      code: rawCode,
      createdAt: Date.now(),
    }).catch(() => undefined);
    const permissionPromise = chrome.permissions.request({
      origins: [normalized.originPattern],
    });

    void (async () => {
      try {
        const granted = await permissionPromise;
        await stagePromise;
        if (!granted) {
          await clearPendingPair();
          showPairError(t("errPermissionDenied"));
          return;
        }

        const res = await send({
          type: "pair",
          serverUrl: normalized.baseUrl,
          code: rawCode,
        });
        if (!res.ok) {
          showPairError(formatPairError(res));
          return;
        }
        pairingCodeInput.value = "";
        render(res.state);
      } catch (err: unknown) {
        await clearPendingPair().catch(() => undefined);
        showPairError(err instanceof Error ? err.message : t("errNetwork"));
      } finally {
        pairSubmit.disabled = false;
        pairSubmit.textContent = t("pairButton");
      }
    })();
  });

  tabModeSelect.addEventListener("change", () => {
    const mode = tabModeSelect.value as TabOpenMode;
    void send({ type: "set_tab_mode", mode }).then((res) => {
      if (res.ok) render(res.state);
    });
  });

  checkNowBtn.addEventListener("click", () => {
    checkNowBtn.disabled = true;
    checkNowBtn.textContent = t("checkingProgress");
    void send({ type: "poll_now" })
      .then((res) => {
        if (res.ok) render(res.state);
      })
      .finally(() => {
        checkNowBtn.disabled = false;
        checkNowBtn.textContent = t("checkNowButton");
      });
  });

  unpairBtn.addEventListener("click", () => {
    unpairBtn.disabled = true;
    void send({ type: "unpair" })
      .then((res) => {
        if (res.ok) render(res.state);
      })
      .finally(() => {
        unpairBtn.disabled = false;
      });
  });

  clearRecentBtn.addEventListener("click", () => {
    void send({ type: "clear_recent" }).then((res) => {
      if (res.ok) render(res.state);
    });
  });

  // Live-refresh the popup when storage updates while popup is open.
  chrome.storage.onChanged.addListener((_changes, area) => {
    if (area !== "local") return;
    void send({ type: "get_state" }).then((res) => {
      if (res.ok) render(res.state);
    });
  });

  void send({ type: "get_state" }).then((res) => {
    if (res.ok) render(res.state);
  });
}

document.addEventListener("DOMContentLoaded", init);
