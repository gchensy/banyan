/**
 * Persistent state in `chrome.storage.local` so MV3 service worker restarts
 * never lose pairing config, active tab tracking, or recent tasks.
 *
 * Privacy (docs/11 §4): full post bodies are never retained after a task finishes;
 * `pendingTask` is kept only while a task is awaiting user notification click or
 * visibility retry, and deleted as soon as it reaches filled/published/failed.
 */

import type { ExtensionTaskOut } from "./api.js";
import type { ExtensionField } from "./fillers/types.js";
import { DEFAULT_TAB_OPEN_MODE, type TabOpenMode } from "./tab-policy.js";

const STORAGE_KEYS = {
  config: "banyan_config",
  status: "banyan_status",
  tasks: "banyan_recent_tasks",
} as const;

const SESSION_KEYS = {
  pendingPair: "banyan_pending_pair",
  pendingPairError: "banyan_pending_pair_error",
} as const;

/** Pending pairing intent expires after 5 min (well within Banyan's 15 min code TTL). */
export const PENDING_PAIR_TTL_MS = 5 * 60 * 1000;

export interface PendingPairIntent {
  serverUrl: string;
  originPattern: string;
  code: string;
  createdAt: number;
}

export interface PendingPairError {
  code?: string;
  error: string;
  retryAfter?: number;
  serverUrl: string;
  createdAt: number;
}

// In-memory fallback used only if `chrome.storage.session` is unavailable in a minimal test mock.
const fallbackSessionStore = new Map<string, unknown>();

async function sessionGet(key: string): Promise<unknown> {
  if (chrome.storage?.session) {
    const raw = await chrome.storage.session.get(key);
    return raw[key];
  }
  return fallbackSessionStore.get(key);
}

async function sessionSet(key: string, value: unknown): Promise<void> {
  if (chrome.storage?.session) {
    await chrome.storage.session.set({ [key]: value });
    return;
  }
  fallbackSessionStore.set(key, structuredClone(value));
}

async function sessionRemove(keys: string[]): Promise<void> {
  if (chrome.storage?.session) {
    await chrome.storage.session.remove(keys);
    return;
  }
  for (const key of keys) {
    fallbackSessionStore.delete(key);
  }
}

const MAX_RECENT_TASKS = 20;

// Serializes read-modify-write operations on `banyan_recent_tasks` so concurrent
// background tasks and tab listeners never clobber each other's updates.
let taskWriteQueue: Promise<void> = Promise.resolve();

function withTaskWriteLock<T>(fn: () => Promise<T>): Promise<T> {
  const result = taskWriteQueue.then(fn, fn);
  taskWriteQueue = result.then(
    () => undefined,
    () => undefined,
  );
  return result;
}

export interface ExtensionConfig {
  serverUrl: string;
  originPattern: string;
  credential: string;
  channelId: string;
  channelName: string;
  pairedAt: string;
  tabOpenMode: TabOpenMode;
}

export type ConnectionHealth = "unpaired" | "connected" | "unauthorized" | "error";

export interface ConnectionStatus {
  state: ConnectionHealth;
  lastPollAt: string | null;
  lastOkAt: string | null;
  lastError: string | null;
}

export type LocalTaskState =
  | "pending_open"
  | "opening"
  | "filling"
  | "waiting_for_focus"
  | "filled"
  | "published"
  | "failed";

export interface LocalTaskRecord {
  taskId: string;
  targetId: string;
  platform: string;
  contentType: string;
  title: string;
  publishUrl: string;
  state: LocalTaskState;
  tabId: number | null;
  unfilled: ExtensionField[];
  postUrl: string | null;
  error: string | null;
  createdAt: string;
  updatedAt: string;
  /** Kept only while state is `pending_open` or `waiting_for_focus`. */
  pendingTask?: ExtensionTaskOut | null;
  /** Remaining fields to attempt when a hidden tab becomes visible. */
  retryFields?: ExtensionField[] | null;
}

export function defaultConnectionStatus(): ConnectionStatus {
  return {
    state: "unpaired",
    lastPollAt: null,
    lastOkAt: null,
    lastError: null,
  };
}

export async function getConfig(): Promise<ExtensionConfig | null> {
  const raw = await chrome.storage.local.get(STORAGE_KEYS.config);
  const cfg = raw[STORAGE_KEYS.config] as ExtensionConfig | undefined;
  if (!cfg || !cfg.serverUrl || !cfg.credential) return null;
  return {
    ...cfg,
    tabOpenMode: cfg.tabOpenMode ?? DEFAULT_TAB_OPEN_MODE,
  };
}

export async function saveConfig(config: ExtensionConfig): Promise<void> {
  await chrome.storage.local.set({ [STORAGE_KEYS.config]: config });
  await sessionRemove([SESSION_KEYS.pendingPair, SESSION_KEYS.pendingPairError]);
}

export function clearConfig(): Promise<void> {
  return withTaskWriteLock(async () => {
    await chrome.storage.local.remove([STORAGE_KEYS.config, STORAGE_KEYS.tasks]);
    await chrome.storage.local.set({ [STORAGE_KEYS.status]: defaultConnectionStatus() });
    await sessionRemove([SESSION_KEYS.pendingPair, SESSION_KEYS.pendingPairError]);
  });
}

export async function savePendingPair(intent: PendingPairIntent): Promise<void> {
  await sessionRemove([SESSION_KEYS.pendingPairError]);
  await sessionSet(SESSION_KEYS.pendingPair, intent);
}

export async function getPendingPair(nowMs: number = Date.now()): Promise<PendingPairIntent | null> {
  const raw = (await sessionGet(SESSION_KEYS.pendingPair)) as PendingPairIntent | undefined;
  if (!raw || !raw.serverUrl || !raw.originPattern || !raw.code || typeof raw.createdAt !== "number") {
    return null;
  }
  if (nowMs - raw.createdAt > PENDING_PAIR_TTL_MS || nowMs < raw.createdAt - 60_000) {
    await sessionRemove([SESSION_KEYS.pendingPair]);
    return null;
  }
  return raw;
}

export async function clearPendingPair(): Promise<void> {
  await sessionRemove([SESSION_KEYS.pendingPair]);
}

export async function savePendingPairError(err: PendingPairError): Promise<void> {
  await sessionSet(SESSION_KEYS.pendingPairError, err);
}

export async function consumePendingPairError(
  nowMs: number = Date.now(),
): Promise<PendingPairError | null> {
  const raw = (await sessionGet(SESSION_KEYS.pendingPairError)) as PendingPairError | undefined;
  await sessionRemove([SESSION_KEYS.pendingPairError]);
  if (!raw || !raw.error || typeof raw.createdAt !== "number") {
    return null;
  }
  if (nowMs - raw.createdAt > PENDING_PAIR_TTL_MS || nowMs < raw.createdAt - 60_000) {
    return null;
  }
  return raw;
}

export async function clearPendingPairError(): Promise<void> {
  await sessionRemove([SESSION_KEYS.pendingPairError]);
}

export async function getConnectionStatus(): Promise<ConnectionStatus> {
  const raw = await chrome.storage.local.get(STORAGE_KEYS.status);
  const status = raw[STORAGE_KEYS.status] as ConnectionStatus | undefined;
  return status ?? defaultConnectionStatus();
}

export async function saveConnectionStatus(status: ConnectionStatus): Promise<void> {
  await chrome.storage.local.set({ [STORAGE_KEYS.status]: status });
}

export async function getRecentTasks(): Promise<LocalTaskRecord[]> {
  const raw = await chrome.storage.local.get(STORAGE_KEYS.tasks);
  const list = raw[STORAGE_KEYS.tasks] as LocalTaskRecord[] | undefined;
  return Array.isArray(list) ? list : [];
}

export function saveRecentTasks(tasks: LocalTaskRecord[]): Promise<void> {
  return withTaskWriteLock(async () => {
    const trimmed = tasks.slice(0, MAX_RECENT_TASKS);
    await chrome.storage.local.set({ [STORAGE_KEYS.tasks]: trimmed });
  });
}

export function clearCompletedRecentTasks(): Promise<LocalTaskRecord[]> {
  return withTaskWriteLock(async () => {
    const current = await getRecentTasks();
    const keep = current.filter(
      (t) =>
        t.state === "pending_open" ||
        t.state === "opening" ||
        t.state === "filling" ||
        t.state === "waiting_for_focus",
    );
    const trimmed = keep.slice(0, MAX_RECENT_TASKS);
    await chrome.storage.local.set({ [STORAGE_KEYS.tasks]: trimmed });
    return trimmed;
  });
}

export function upsertTaskRecord(record: LocalTaskRecord): Promise<LocalTaskRecord[]> {
  return withTaskWriteLock(async () => {
    const tasks = await getRecentTasks();
    const idx = tasks.findIndex((t) => t.taskId === record.taskId);
    // Strip sensitive/large task payload once the task no longer needs deferred execution.
    const sanitized: LocalTaskRecord =
      record.state === "pending_open" || record.state === "waiting_for_focus"
        ? record
        : { ...record, pendingTask: null, retryFields: null };

    if (idx >= 0) {
      tasks[idx] = sanitized;
    } else {
      tasks.unshift(sanitized);
    }
    const trimmed = tasks.slice(0, MAX_RECENT_TASKS);
    await chrome.storage.local.set({ [STORAGE_KEYS.tasks]: trimmed });
    return trimmed;
  });
}

export async function findTaskById(taskId: string): Promise<LocalTaskRecord | null> {
  const tasks = await getRecentTasks();
  return tasks.find((t) => t.taskId === taskId) ?? null;
}

export async function findTaskByTabId(tabId: number): Promise<LocalTaskRecord | null> {
  const tasks = await getRecentTasks();
  // Most recent task associated with this tab.
  return tasks.find((t) => t.tabId === tabId) ?? null;
}

export function displayTitleForTask(task: ExtensionTaskOut): string {
  const title = (task.payload.title ?? "").trim();
  if (title) return title.slice(0, 80);
  return "";
}
