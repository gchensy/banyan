/**
 * Banyan MV3 service worker (docs/05 §5.2, docs/09 §2, extension/README.md).
 *
 * Responsibilities:
 *   - Pairing with Banyan (`POST /api/v1/extension/pair`) after popup obtains optional host permission.
 *   - Polling `GET /api/v1/extension/tasks` every 30 s via `chrome.alarms` (idle when unpaired).
 *   - Opening publish pages via the isolated tab-opening policy (`src/tab-policy.ts`).
 *   - Streaming media from Banyan with Bearer auth to the injected content script in safe chunks.
 *   - Injecting `content.js` into ONLY the opened publish tab via `chrome.scripting.executeScript`.
 *   - Retrying unfilled fields when a throttled background tab becomes active (docs/05 §5.2).
 *   - Reporting `filled` / `failed` and harvesting unambiguous `published` post URLs on navigation.
 */

import {
  BanyanApiError,
  claimTasks,
  fetchTaskMedia,
  normalizeServerUrl,
  pairExtension,
  reportTaskFailed,
  reportTaskFilled,
  reportTaskPublished,
  type ExtensionTaskOut,
} from "./api.js";
import type { ExtensionField } from "./fillers/types.js";
import {
  bytesToBase64,
  filenameForMedia,
  readFixedChunks,
  selectMediaIndicesToDownload,
  type MediaTransferMeta,
} from "./media-transfer.js";
import {
  FILL_PORT_NAME,
  type BackgroundToContentMessage,
  type ContentToBackgroundMessage,
  type PopupRequest,
  type PopupResponse,
  type PopupStateSnapshot,
} from "./protocol.js";
import {
  clearCompletedRecentTasks,
  clearConfig,
  clearPendingPair,
  clearPendingPairError,
  consumePendingPairError,
  defaultConnectionStatus,
  displayTitleForTask,
  findTaskById,
  findTaskByTabId,
  getConfig,
  getConnectionStatus,
  getPendingPair,
  getRecentTasks,
  saveConfig,
  saveConnectionStatus,
  savePendingPairError,
  upsertTaskRecord,
  type ExtensionConfig,
  type LocalTaskRecord,
} from "./storage.js";
import { decideTabOpenAction, DEFAULT_TAB_OPEN_MODE, type TabOpenMode } from "./tab-policy.js";
import { isAllowedPublishUrl, isLikelyLoginUrl, matchPublishedPostUrl, PUBLISH_HOSTS } from "./url-matcher.js";

const POLL_ALARM_NAME = "banyan-poll-tasks";
const POLL_PERIOD_MINUTES = 0.5; // 30 seconds (docs/05 §5.2)
const TAB_LOAD_TIMEOUT_MS = 25_000;
const MEDIA_ACK_TIMEOUT_MS = 30_000;
const FILL_RESPONSE_TIMEOUT_MS = 60_000;
const NOTIFICATION_PREFIX = "banyan-task:";

const AUTO_PAIR_DEDUP_MS = 15_000;

let pollInFlight: Promise<void> | null = null;
let pairInFlight: { key: string; promise: Promise<PopupResponse> } | null = null;
let lastCompletedPair: { key: string; completedAt: number; response: PopupResponse } | null = null;
const activeTasksInMemory = new Set<string>();
const publishingTasksInMemory = new Set<string>();

function nowIso(): string {
  return new Date().toISOString();
}

function getExtensionVersion(): string {
  try {
    return chrome.runtime.getManifest().version;
  } catch {
    return "0.1.1";
  }
}

function i18n(key: string, substitutions?: string | string[]): string {
  try {
    return chrome.i18n.getMessage(key, substitutions) || key;
  } catch {
    return key;
  }
}

async function ensurePollAlarm(paired: boolean): Promise<void> {
  if (!paired) {
    await chrome.alarms.clear(POLL_ALARM_NAME);
    return;
  }
  const existing = await chrome.alarms.get(POLL_ALARM_NAME);
  if (!existing || existing.periodInMinutes !== POLL_PERIOD_MINUTES) {
    await chrome.alarms.create(POLL_ALARM_NAME, { periodInMinutes: POLL_PERIOD_MINUTES });
  }
}

async function tabExists(tabId: number): Promise<boolean> {
  try {
    await chrome.tabs.get(tabId);
    return true;
  } catch {
    return false;
  }
}

function waitForTabComplete(tabId: number, timeoutMs: number = TAB_LOAD_TIMEOUT_MS): Promise<chrome.tabs.Tab> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(onUpdated);
      chrome.tabs.onRemoved.removeListener(onRemoved);
    };

    const onUpdated = (id: number, info: chrome.tabs.OnUpdatedInfo, tab: chrome.tabs.Tab) => {
      if (id !== tabId) return;
      if (info.status === "complete") {
        settled = true;
        cleanup();
        resolve(tab);
      }
    };

    const onRemoved = (id: number) => {
      if (id !== tabId) return;
      settled = true;
      cleanup();
      reject(new Error("Publish tab was closed before loading completed"));
    };

    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      cleanup();
      void chrome.tabs.get(tabId).then(resolve, () => {
        reject(new Error("Timed out waiting for publish tab to load"));
      });
    }, timeoutMs);

    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.onRemoved.addListener(onRemoved);

    // Handle the case where the tab already completed before listeners attached.
    void chrome.tabs.get(tabId).then((tab) => {
      if (!settled && tab.status === "complete") {
        settled = true;
        cleanup();
        resolve(tab);
      }
    }).catch(() => {
      // Tab might have closed immediately; onRemoved or timeout handles it.
    });
  });
}

function sendChunkWithAck(
  port: chrome.runtime.Port,
  transferId: string,
  seq: number,
  base64: string,
): Promise<void> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      clearTimeout(timer);
      port.onMessage.removeListener(onMessage);
      port.onDisconnect.removeListener(onDisconnect);
    };
    const onMessage = (raw: unknown) => {
      const msg = raw as ContentToBackgroundMessage;
      if (msg.type === "media-ack" && msg.transferId === transferId && msg.seq === seq) {
        settled = true;
        cleanup();
        resolve();
      } else if (msg.type === "fill-error") {
        settled = true;
        cleanup();
        reject(new Error(msg.error));
      }
    };
    const onDisconnect = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error("Content script disconnected during media transfer"));
    };
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error("Timed out waiting for media chunk acknowledgement"));
    }, MEDIA_ACK_TIMEOUT_MS);

    port.onMessage.addListener(onMessage);
    port.onDisconnect.addListener(onDisconnect);
    const msg: BackgroundToContentMessage = { type: "media-chunk", transferId, seq, base64 };
    port.postMessage(msg);
  });
}

function finishTransferWithAck(port: chrome.runtime.Port, transferId: string): Promise<void> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      clearTimeout(timer);
      port.onMessage.removeListener(onMessage);
      port.onDisconnect.removeListener(onDisconnect);
    };
    const onMessage = (raw: unknown) => {
      const msg = raw as ContentToBackgroundMessage;
      if (msg.type === "media-done" && msg.transferId === transferId) {
        settled = true;
        cleanup();
        resolve();
      } else if (msg.type === "fill-error") {
        settled = true;
        cleanup();
        reject(new Error(msg.error));
      }
    };
    const onDisconnect = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error("Content script disconnected finalizing media transfer"));
    };
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error("Timed out finalizing media transfer"));
    }, MEDIA_ACK_TIMEOUT_MS);

    port.onMessage.addListener(onMessage);
    port.onDisconnect.addListener(onDisconnect);
    const msg: BackgroundToContentMessage = { type: "media-end", transferId };
    port.postMessage(msg);
  });
}

async function streamMediaToTabPort(
  port: chrome.runtime.Port,
  config: ExtensionConfig,
  task: ExtensionTaskOut,
  fields: readonly ExtensionField[],
): Promise<{ failedCount: number }> {
  const indices = selectMediaIndicesToDownload(task.payload, fields);
  let failedCount = 0;

  for (const idx of indices) {
    const item = task.payload.media[idx];
    if (!item) continue;
    const transferId = `${task.id}:${idx}`;
    try {
      const response = await fetchTaskMedia(config.serverUrl, config.credential, task.id, idx);
      const responseMime = response.headers.get("content-type");
      const mime = responseMime || item.mime || "application/octet-stream";
      const meta: MediaTransferMeta = {
        index: idx,
        filename: filenameForMedia(item, idx, responseMime),
        mime,
        role: item.role,
        kind: item.kind,
        position: item.position,
      };
      const startMsg: BackgroundToContentMessage = { type: "media-start", transferId, meta };
      port.postMessage(startMsg);

      let seq = 0;
      for await (const chunk of readFixedChunks(response)) {
        await sendChunkWithAck(port, transferId, seq, bytesToBase64(chunk));
        seq += 1;
      }
      await finishTransferWithAck(port, transferId);
    } catch {
      failedCount += 1;
      try {
        const abortMsg: BackgroundToContentMessage = { type: "media-abort", transferId };
        port.postMessage(abortMsg);
      } catch {
        // Port may already be closed.
      }
    }
  }

  return { failedCount };
}

interface ContentFillOutcome {
  filled: ExtensionField[];
  unfilled: ExtensionField[];
  notes?: string[];
  visibilityState: DocumentVisibilityState;
  tabUrl: string;
}

function requestFillOverPort(
  port: chrome.runtime.Port,
  task: ExtensionTaskOut,
  fields: readonly ExtensionField[],
): Promise<ContentFillOutcome> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      clearTimeout(timer);
      port.onMessage.removeListener(onMessage);
      port.onDisconnect.removeListener(onDisconnect);
    };
    const onMessage = (raw: unknown) => {
      const msg = raw as ContentToBackgroundMessage;
      if (msg.type === "fill-result") {
        settled = true;
        cleanup();
        resolve({
          filled: msg.filled,
          unfilled: msg.unfilled,
          notes: msg.notes,
          visibilityState: msg.visibilityState,
          tabUrl: msg.tabUrl,
        });
      } else if (msg.type === "fill-error") {
        settled = true;
        cleanup();
        reject(new Error(msg.error));
      }
    };
    const onDisconnect = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error("Publish page closed or reloaded during prefill"));
    };
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error("Timed out waiting for publish page filler"));
    }, FILL_RESPONSE_TIMEOUT_MS);

    port.onMessage.addListener(onMessage);
    port.onDisconnect.addListener(onDisconnect);

    const runMsg: BackgroundToContentMessage = {
      type: "fill-run",
      payload: task.payload,
      fields: [...fields],
    };
    port.postMessage(runMsg);
  });
}

async function executeFillInTab(
  config: ExtensionConfig,
  task: ExtensionTaskOut,
  tabId: number,
  fields: readonly ExtensionField[],
): Promise<ContentFillOutcome> {
  await chrome.scripting.executeScript({
    target: { tabId },
    files: ["content.js"],
  });

  const port = chrome.tabs.connect(tabId, { name: FILL_PORT_NAME });
  try {
    await streamMediaToTabPort(port, config, task, fields);
    return await requestFillOverPort(port, task, fields);
  } finally {
    try {
      port.disconnect();
    } catch {
      // Already disconnected.
    }
  }
}

async function openAndFillTask(
  config: ExtensionConfig,
  task: ExtensionTaskOut,
  options?: { existingTabId?: number; fieldsOverride?: ExtensionField[]; isVisibilityRetry?: boolean },
): Promise<void> {
  if (activeTasksInMemory.has(task.id)) return;
  activeTasksInMemory.add(task.id);

  const publishUrl = task.payload.publish_url;
  const fieldsToFill = options?.fieldsOverride ?? task.payload.fields ?? [];

  let record: LocalTaskRecord = {
    taskId: task.id,
    targetId: task.target_id,
    platform: task.platform_code,
    contentType: task.payload.content_type,
    title: displayTitleForTask(task),
    publishUrl,
    state: "opening",
    tabId: options?.existingTabId ?? null,
    unfilled: [],
    postUrl: null,
    error: null,
    createdAt: task.created_at,
    updatedAt: nowIso(),
  };

  try {
    if (!isAllowedPublishUrl(publishUrl)) {
      throw new Error(`Unsupported publish_url: ${publishUrl}`);
    }

    await upsertTaskRecord(record);

    let tabId = options?.existingTabId ?? null;
    if (tabId == null) {
      const tab = await chrome.tabs.create({ url: publishUrl, active: true });
      if (tab.id == null) {
        throw new Error("Browser did not return a tab id");
      }
      tabId = tab.id;
      record = { ...record, tabId, updatedAt: nowIso() };
      await upsertTaskRecord(record);
    }

    // Platforms with empty `extension_fills` (e.g. xiaohongshu, zhihu): only open the publish page
    // and report `filled` so Banyan's Publish Center shows copy-guidance cleanly (docs/05 §5.2).
    if (fieldsToFill.length === 0) {
      await reportTaskFilled(config.serverUrl, config.credential, task.id, {
        unfilled: [],
        tab_url: publishUrl,
      });
      await upsertTaskRecord({
        ...record,
        state: "filled",
        unfilled: [],
        updatedAt: nowIso(),
      });
      return;
    }

    const loadedTab = await waitForTabComplete(tabId);
    // Without the broad "tabs" permission, Chromium clears `tab.url` whenever a tab redirects off
    // our 5 permitted publish hosts (e.g. member.bilibili.com -> passport.bilibili.com).
    if (!loadedTab.url || isLikelyLoginUrl(loadedTab.url)) {
      const loginErr = "Platform redirected to login page; sign in and retry";
      await reportTaskFailed(config.serverUrl, config.credential, task.id, loginErr);
      await upsertTaskRecord({
        ...record,
        state: "failed",
        error: loginErr,
        updatedAt: nowIso(),
      });
      return;
    }
    const currentUrl = loadedTab.url;

    record = { ...record, state: "filling", updatedAt: nowIso() };
    await upsertTaskRecord(record);

    const outcome = await executeFillInTab(config, task, tabId, fieldsToFill);

    // Background tab throttling recovery (docs/05 §5.2): if the tab was hidden while filling
    // and some fields could not be found (e.g. modal did not render in a hidden tab), wait
    // once for the user to activate the tab and retry only the remaining unfilled fields.
    if (
      !options?.isVisibilityRetry &&
      outcome.visibilityState === "hidden" &&
      outcome.unfilled.length > 0
    ) {
      await upsertTaskRecord({
        ...record,
        state: "waiting_for_focus",
        unfilled: outcome.unfilled,
        pendingTask: task,
        retryFields: outcome.unfilled,
        updatedAt: nowIso(),
      });
      return;
    }

    const tabUrl = outcome.tabUrl || currentUrl;
    await reportTaskFilled(config.serverUrl, config.credential, task.id, {
      unfilled: outcome.unfilled,
      tab_url: tabUrl,
    });
    await upsertTaskRecord({
      ...record,
      state: "filled",
      unfilled: outcome.unfilled,
      updatedAt: nowIso(),
    });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    try {
      await reportTaskFailed(config.serverUrl, config.credential, task.id, message);
    } catch {
      // Ignore secondary reporting errors; task remains failed locally.
    }
    await upsertTaskRecord({
      ...record,
      state: "failed",
      error: message.slice(0, 500),
      updatedAt: nowIso(),
    });
  } finally {
    activeTasksInMemory.delete(task.id);
  }
}

async function notifyPendingTask(task: ExtensionTaskOut): Promise<void> {
  const notificationId = `${NOTIFICATION_PREFIX}${task.id}`;
  const title = i18n("notifReadyTitle");
  const label = displayTitleForTask(task) || `${task.platform_code} (${task.payload.content_type})`;
  const message = i18n("notifReadyBody", [label]);

  await upsertTaskRecord({
    taskId: task.id,
    targetId: task.target_id,
    platform: task.platform_code,
    contentType: task.payload.content_type,
    title: displayTitleForTask(task),
    publishUrl: task.payload.publish_url,
    state: "pending_open",
    tabId: null,
    unfilled: [],
    postUrl: null,
    error: null,
    createdAt: task.created_at,
    updatedAt: nowIso(),
    pendingTask: task,
  });

  await chrome.notifications.create(notificationId, {
    type: "basic",
    iconUrl: chrome.runtime.getURL("icons/icon-128.png"),
    title,
    message,
    priority: 1,
  });
}

async function handleClaimedTask(config: ExtensionConfig, task: ExtensionTaskOut): Promise<void> {
  if (activeTasksInMemory.has(task.id)) return;

  const existing = await findTaskById(task.id);

  if (existing) {
    if (existing.state === "pending_open") {
      // Already notified user; wait for them to click notification or popup Open button.
      return;
    }
    if (existing.state === "filled" || existing.state === "published") {
      return;
    }
    if (existing.state === "failed") {
      // Previous fail report didn't reach server; surface a notification instead of re-opening tabs in a loop.
      await notifyPendingTask(task);
      return;
    }
    if (existing.tabId != null && (await tabExists(existing.tabId))) {
      if (existing.state === "waiting_for_focus") {
        // Tab is open and waiting for user activation/focus.
        return;
      }
      // Service worker restarted mid-`opening`/`filling` while the tab stayed open:
      // `activeTasksInMemory` is empty for this task, so resume filling on the existing tab.
      void openAndFillTask(config, task, { existingTabId: existing.tabId });
      return;
    }
  }

  const decision = decideTabOpenAction(task, config.tabOpenMode);

  if (decision.action === "notify") {
    await notifyPendingTask(task);
  } else {
    // Launch fill asynchronously so `pollInFlight` finishes promptly and 30s heartbeats stay live.
    void openAndFillTask(config, task);
  }
}

async function runPoll(): Promise<void> {
  const config = await getConfig();
  if (!config) {
    await ensurePollAlarm(false);
    await saveConnectionStatus(defaultConnectionStatus());
    return;
  }

  const pollTime = nowIso();
  const prevStatus = await getConnectionStatus();

  const hasPermission = await chrome.permissions.contains({ origins: [config.originPattern] });
  if (!hasPermission) {
    await saveConnectionStatus({
      state: "error",
      lastPollAt: pollTime,
      lastOkAt: prevStatus.lastOkAt,
      lastError: i18n("errPermissionMissing"),
    });
    return;
  }

  try {
    const tasks = await claimTasks(config.serverUrl, config.credential);
    await saveConnectionStatus({
      state: "connected",
      lastPollAt: pollTime,
      lastOkAt: pollTime,
      lastError: null,
    });

    for (const task of tasks) {
      await handleClaimedTask(config, task);
    }
  } catch (err: unknown) {
    if (err instanceof BanyanApiError && err.status === 401) {
      await saveConnectionStatus({
        state: "unauthorized",
        lastPollAt: pollTime,
        lastOkAt: prevStatus.lastOkAt,
        lastError: err.message,
      });
      return;
    }
    const message = err instanceof Error ? err.message : String(err);
    await saveConnectionStatus({
      state: "error",
      lastPollAt: pollTime,
      lastOkAt: prevStatus.lastOkAt,
      lastError: message,
    });
  }
}

export function pollTasks(): Promise<void> {
  if (!pollInFlight) {
    pollInFlight = runPoll().finally(() => {
      pollInFlight = null;
    });
  }
  return pollInFlight;
}

async function buildPopupState(options?: {
  consumePairError?: boolean;
}): Promise<PopupStateSnapshot> {
  const [config, status, recentTasks] = await Promise.all([
    getConfig(),
    getConnectionStatus(),
    getRecentTasks(),
  ]);
  const lastPairError =
    !config && options?.consumePairError ? await consumePendingPairError() : null;
  if (!config) {
    return { config: null, status, recentTasks, lastPairError };
  }
  const { credential: _redacted, ...publicConfig } = config;
  return { config: publicConfig, status, recentTasks, lastPairError: null };
}

function pairDedupKey(baseUrl: string, code: string): string {
  return `${baseUrl}\n${code.trim().toUpperCase()}`;
}

async function handlePair(
  rawServerUrl: string,
  code: string,
  options?: { fromPermissionGrant?: boolean },
): Promise<PopupResponse> {
  const fromPermissionGrant = options?.fromPermissionGrant === true;
  let normalized;
  try {
    normalized = normalizeServerUrl(rawServerUrl);
  } catch (err: unknown) {
    return { ok: false, code: "INVALID_URL", error: err instanceof Error ? err.message : String(err) };
  }

  const key = pairDedupKey(normalized.baseUrl, code);

  // Deduplicate if Chrome fired `permissions.onAdded` concurrently with the popup's `pair` message.
  if (pairInFlight?.key === key) {
    const response = await pairInFlight.promise;
    if (!fromPermissionGrant) {
      await clearPendingPairError();
    }
    return response;
  }
  if (
    lastCompletedPair &&
    lastCompletedPair.key === key &&
    Date.now() - lastCompletedPair.completedAt < AUTO_PAIR_DEDUP_MS
  ) {
    const cached = lastCompletedPair.response;
    if (!fromPermissionGrant) {
      lastCompletedPair = null;
      await clearPendingPairError();
    }
    return cached;
  }

  // Register `pairInFlight` synchronously before any `await` so concurrent
  // `permissions.onAdded` and popup `pair` calls always share one network request.
  const run = (async (): Promise<PopupResponse> => {
    const hasPermission = await chrome.permissions.contains({ origins: [normalized.originPattern] });
    if (!hasPermission) {
      return { ok: false, code: "PERMISSION_DENIED", error: i18n("errPermissionDenied") };
    }

    await clearPendingPair();
    await clearPendingPairError();

    try {
      const paired = await pairExtension(normalized.baseUrl, code, getExtensionVersion());
      const config: ExtensionConfig = {
        serverUrl: normalized.baseUrl,
        originPattern: normalized.originPattern,
        credential: paired.credential,
        channelId: paired.channel.id,
        channelName: paired.channel.name,
        pairedAt: nowIso(),
        tabOpenMode: DEFAULT_TAB_OPEN_MODE,
      };
      await saveConfig(config);
      await saveConnectionStatus({
        state: "connected",
        lastPollAt: nowIso(),
        lastOkAt: nowIso(),
        lastError: null,
      });
      await ensurePollAlarm(true);
      void pollTasks();
      return { ok: true, state: await buildPopupState() };
    } catch (err: unknown) {
      let failure: Extract<PopupResponse, { ok: false }>;
      if (err instanceof BanyanApiError) {
        const retryAfter =
          err.details && !Array.isArray(err.details) && typeof err.details.retry_after === "number"
            ? err.details.retry_after
            : undefined;
        failure = { ok: false, code: err.code, error: err.message, retryAfter };
      } else {
        failure = {
          ok: false,
          code: "NETWORK_ERROR",
          error: err instanceof Error ? err.message : String(err),
        };
      }
      if (fromPermissionGrant) {
        await savePendingPairError({
          code: failure.code,
          error: failure.error,
          retryAfter: failure.retryAfter,
          serverUrl: normalized.baseUrl,
          createdAt: Date.now(),
        });
      }
      return failure;
    }
  })();

  pairInFlight = { key, promise: run };
  try {
    const response = await run;
    lastCompletedPair = { key, completedAt: Date.now(), response };
    return response;
  } finally {
    if (pairInFlight?.promise === run) {
      pairInFlight = null;
    }
  }
}

async function handleUnpair(): Promise<PopupResponse> {
  lastCompletedPair = null;
  const existing = await getConfig();
  await ensurePollAlarm(false);
  await clearConfig();

  // Revoke optional host permission if it is not one of the built-in publish hosts.
  if (existing?.originPattern) {
    try {
      const host = new URL(existing.serverUrl).hostname;
      if (!PUBLISH_HOSTS.has(host)) {
        await chrome.permissions.remove({ origins: [existing.originPattern] });
      }
    } catch {
      // Ignore permission removal errors.
    }
  }

  return { ok: true, state: await buildPopupState() };
}

async function handleSetTabMode(mode: TabOpenMode): Promise<PopupResponse> {
  const config = await getConfig();
  if (config) {
    await saveConfig({ ...config, tabOpenMode: mode });
  }
  return { ok: true, state: await buildPopupState() };
}

async function handleOpenPendingTask(taskId: string): Promise<PopupResponse> {
  const config = await getConfig();
  const record = await findTaskById(taskId);
  if (config && record?.pendingTask) {
    void chrome.notifications.clear(`${NOTIFICATION_PREFIX}${taskId}`);
    void openAndFillTask(config, record.pendingTask);
  }
  return { ok: true, state: await buildPopupState() };
}

async function handleFocusTab(tabId: number): Promise<PopupResponse> {
  try {
    const tab = await chrome.tabs.update(tabId, { active: true });
    if (tab?.windowId != null) {
      await chrome.windows.update(tab.windowId, { focused: true });
    }
  } catch {
    // Tab may have been closed.
  }
  return { ok: true, state: await buildPopupState() };
}

async function handlePopupMessage(request: PopupRequest): Promise<PopupResponse> {
  switch (request.type) {
    case "get_state":
      return { ok: true, state: await buildPopupState({ consumePairError: true }) };
    case "pair":
      return handlePair(request.serverUrl, request.code);
    case "unpair":
      return handleUnpair();
    case "poll_now":
      await pollTasks();
      return { ok: true, state: await buildPopupState() };
    case "set_tab_mode":
      return handleSetTabMode(request.mode);
    case "open_pending_task":
      return handleOpenPendingTask(request.taskId);
    case "focus_tab":
      return handleFocusTab(request.tabId);
    case "clear_recent": {
      await clearCompletedRecentTasks();
      return { ok: true, state: await buildPopupState() };
    }
  }
}

// --- Chrome event listeners ---

chrome.runtime.onInstalled.addListener(() => {
  void getConfig().then(async (config) => {
    await ensurePollAlarm(Boolean(config));
    if (config) {
      await pollTasks();
    }
  });
});

chrome.runtime.onStartup.addListener(() => {
  void getConfig().then(async (config) => {
    await ensurePollAlarm(Boolean(config));
    if (config) {
      await pollTasks();
    }
  });
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === POLL_ALARM_NAME) {
    void pollTasks();
  }
});

// Complete first-time pairing automatically when Chromium closes the toolbar popup
// while displaying the native optional host-permission prompt.
chrome.permissions?.onAdded?.addListener((permissions) => {
  if (!permissions.origins || permissions.origins.length === 0) return;
  void (async () => {
    const pending = await getPendingPair();
    if (!pending) return;
    const granted = await chrome.permissions.contains({ origins: [pending.originPattern] });
    if (!granted) return;
    await handlePair(pending.serverUrl, pending.code, { fromPermissionGrant: true });
  })();
});

chrome.notifications.onClicked.addListener((notificationId) => {
  if (!notificationId.startsWith(NOTIFICATION_PREFIX)) return;
  const taskId = notificationId.slice(NOTIFICATION_PREFIX.length);
  void chrome.notifications.clear(notificationId);
  void (async () => {
    const [config, record] = await Promise.all([getConfig(), findTaskById(taskId)]);
    if (config && record?.pendingTask) {
      await openAndFillTask(config, record.pendingTask);
    }
  })();
});

async function retryWaitingFocusForTab(tabId: number): Promise<void> {
  const record = await findTaskByTabId(tabId);
  if (!record || record.state !== "waiting_for_focus" || !record.pendingTask) return;
  const config = await getConfig();
  if (!config) return;
  await openAndFillTask(config, record.pendingTask, {
    existingTabId: tabId,
    fieldsOverride: record.retryFields ?? record.unfilled,
    isVisibilityRetry: true,
  });
}

// Retry remaining unfilled fields when the user switches to a tab or refocuses a window
// that was hidden/throttled while filling (docs/05 §5.2).
chrome.tabs.onActivated.addListener(({ tabId }) => {
  void retryWaitingFocusForTab(tabId);
});

chrome.windows?.onFocusChanged?.addListener((windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE || windowId < 0) return;
  void chrome.tabs.query({ active: true, windowId }).then((activeTabs) => {
    for (const tab of activeTabs) {
      if (tab.id != null) {
        void retryWaitingFocusForTab(tab.id);
      }
    }
  });
});

// Harvest published post permalink if the platform navigates to it after the user clicks publish.
chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const url = changeInfo.url ?? tab.url;
  if (!url) return;

  void (async () => {
    const record = await findTaskByTabId(tabId);
    if (!record || record.state !== "filled" || publishingTasksInMemory.has(record.taskId)) return;
    const postUrl = matchPublishedPostUrl(
      record.platform,
      record.contentType,
      url,
      record.publishUrl,
    );
    if (!postUrl) return;
    const config = await getConfig();
    if (!config) return;

    publishingTasksInMemory.add(record.taskId);
    try {
      await reportTaskPublished(config.serverUrl, config.credential, record.taskId, postUrl);
      await upsertTaskRecord({
        ...record,
        state: "published",
        postUrl,
        tabId: null,
        updatedAt: nowIso(),
      });
    } catch {
      // If reporting fails transiently, leave state as `filled` so manual backfill still works.
    } finally {
      publishingTasksInMemory.delete(record.taskId);
    }
  })();
});

chrome.tabs.onRemoved.addListener((tabId) => {
  void (async () => {
    const record = await findTaskByTabId(tabId);
    if (!record) return;
    if (record.state === "waiting_for_focus") {
      const config = await getConfig();
      const err = "Publish tab closed before prefill completed";
      if (config) {
        try {
          await reportTaskFailed(config.serverUrl, config.credential, record.taskId, err);
        } catch {
          // Ignore reporting errors.
        }
      }
      await upsertTaskRecord({
        ...record,
        state: "failed",
        tabId: null,
        error: err,
        updatedAt: nowIso(),
      });
    } else if (record.state === "filled") {
      // User closed tab after filling; clear tabId (they can still backfill link in Banyan).
      await upsertTaskRecord({
        ...record,
        tabId: null,
        updatedAt: nowIso(),
      });
    }
  })();
});

chrome.runtime.onMessage.addListener((raw: unknown, sender, sendResponse) => {
  // Only accept commands from our own extension pages (popup), never from content scripts in web tabs.
  if (sender.id !== chrome.runtime.id || sender.tab != null) return false;
  const req = raw as PopupRequest;
  if (!req || typeof req.type !== "string") return false;
  void handlePopupMessage(req).then(sendResponse, (err: unknown) => {
    sendResponse({
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    } satisfies PopupResponse);
  });
  return true;
});
