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

const MAX_RECENT_TASKS = 20;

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
}

export async function clearConfig(): Promise<void> {
  await chrome.storage.local.remove([STORAGE_KEYS.config, STORAGE_KEYS.tasks]);
  await chrome.storage.local.set({ [STORAGE_KEYS.status]: defaultConnectionStatus() });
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

export async function saveRecentTasks(tasks: LocalTaskRecord[]): Promise<void> {
  const trimmed = tasks.slice(0, MAX_RECENT_TASKS);
  await chrome.storage.local.set({ [STORAGE_KEYS.tasks]: trimmed });
}

export async function upsertTaskRecord(record: LocalTaskRecord): Promise<LocalTaskRecord[]> {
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
  await saveRecentTasks(tasks);
  return tasks;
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
