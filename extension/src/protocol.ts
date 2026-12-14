/**
 * Typed message contracts between popup <-> background and background <-> content script.
 */

import type { ExtensionField, TaskPayload } from "./fillers/types.js";
import type { MediaTransferMeta } from "./media-transfer.js";
import type {
  ConnectionStatus,
  ExtensionConfig,
  LocalTaskRecord,
  PendingPairError,
} from "./storage.js";
import type { TabOpenMode } from "./tab-policy.js";

export const FILL_PORT_NAME = "banyan-fill-port";

// --- background -> content (over chrome.runtime.Port) ---

export type BackgroundToContentMessage =
  | {
      type: "media-start";
      transferId: string;
      meta: MediaTransferMeta;
    }
  | {
      type: "media-chunk";
      transferId: string;
      seq: number;
      base64: string;
    }
  | {
      type: "media-end";
      transferId: string;
    }
  | {
      type: "media-abort";
      transferId: string;
    }
  | {
      type: "fill-run";
      payload: TaskPayload;
      fields: ExtensionField[];
    };

// --- content -> background (over chrome.runtime.Port) ---

export type ContentToBackgroundMessage =
  | {
      type: "media-ack";
      transferId: string;
      seq: number;
    }
  | {
      type: "media-done";
      transferId: string;
    }
  | {
      type: "fill-result";
      filled: ExtensionField[];
      unfilled: ExtensionField[];
      notes?: string[];
      visibilityState: DocumentVisibilityState;
      tabUrl: string;
    }
  | {
      type: "fill-error";
      error: string;
    };

// --- popup -> background (over chrome.runtime.sendMessage) ---

export type PopupRequest =
  | { type: "get_state" }
  | { type: "pair"; serverUrl: string; code: string }
  | { type: "unpair" }
  | { type: "poll_now" }
  | { type: "set_tab_mode"; mode: TabOpenMode }
  | { type: "open_pending_task"; taskId: string }
  | { type: "focus_tab"; tabId: number }
  | { type: "clear_recent" };

export interface PopupStateSnapshot {
  config: Omit<ExtensionConfig, "credential"> | null;
  status: ConnectionStatus;
  recentTasks: LocalTaskRecord[];
  /** One-shot error from a background auto-pair that ran after Chrome closed the popup. */
  lastPairError?: PendingPairError | null;
}

export type PopupResponse =
  | { ok: true; state: PopupStateSnapshot }
  | { ok: false; code?: string; error: string; retryAfter?: number };
