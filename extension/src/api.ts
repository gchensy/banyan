/**
 * HTTP client for Banyan's browser-extension API (docs/09 §2, backend/banyan/routes/extension.py).
 *
 * Always sends `credentials: "omit"` — the extension API uses only the pairing code
 * or `Authorization: Bearer banyan_ext_…` and never reads or sends browser cookies.
 */

import type { ExtensionField, TaskPayload } from "./fillers/types.js";

const API_PREFIX = "/api/v1/extension";

export interface PairedChannel {
  id: string;
  name: string;
}

export interface PairedOut {
  credential: string;
  channel: PairedChannel;
}

export type BackendTaskState =
  | "queued"
  | "claimed"
  | "filled"
  | "failed"
  | "published"
  | "cancelled";

export interface ExtensionTaskOut {
  id: string;
  target_id: string;
  platform_code: string;
  state: BackendTaskState;
  payload: TaskPayload;
  /** True when the publish job/target was scheduled; defaults to false if omitted. */
  scheduled?: boolean;
  created_at: string;
}

export interface ApiErrorBody {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown> | unknown[];
  };
}

export class BanyanApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown> | unknown[];

  constructor(
    status: number,
    code: string,
    message: string,
    details?: Record<string, unknown> | unknown[],
  ) {
    super(message);
    this.name = "BanyanApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export interface NormalizedServerUrl {
  /** Normalized base URL with no trailing slash (e.g. "http://127.0.0.1:8010"). */
  baseUrl: string;
  /** Chrome optional host permission pattern (e.g. "http://127.0.0.1:8010/*"). */
  originPattern: string;
  origin: string;
}

/**
 * Validates and normalizes a user-entered Banyan server URL.
 * Accepts only `http:` and `https:` URLs without credentials.
 */
export function normalizeServerUrl(raw: string): NormalizedServerUrl {
  const trimmed = raw.trim();
  if (!trimmed) {
    throw new Error("Server URL is required");
  }
  // Prepend http:// only for bare host[:port][/path] inputs; keep explicit schemes (ftp:, javascript:, etc.) so validation rejects them.
  const hasExplicitScheme =
    /^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(trimmed) ||
    /^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d+(?:\/|$))/.test(trimmed);
  const withScheme = hasExplicitScheme ? trimmed : `http://${trimmed}`;
  let parsed: URL;
  try {
    parsed = new URL(withScheme);
  } catch {
    throw new Error("Invalid server URL");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("Server URL must use http or https");
  }
  if (!parsed.hostname) {
    throw new Error("Server URL must include a host");
  }
  if (parsed.username || parsed.password) {
    throw new Error("Server URL must not contain credentials");
  }
  const cleanPath = parsed.pathname.replace(/\/+$/, "");
  const baseUrl = `${parsed.origin}${cleanPath}`;
  return {
    baseUrl,
    origin: parsed.origin,
    originPattern: `${parsed.origin}/*`,
  };
}

async function parseError(response: Response): Promise<BanyanApiError> {
  let code = `HTTP_${response.status}`;
  let message = response.statusText || `HTTP ${response.status}`;
  let details: Record<string, unknown> | unknown[] | undefined;

  try {
    const data = (await response.json()) as ApiErrorBody;
    if (data?.error) {
      if (typeof data.error.code === "string" && data.error.code) code = data.error.code;
      if (typeof data.error.message === "string" && data.error.message) message = data.error.message;
      details = data.error.details;
    }
  } catch {
    // Response was not JSON; keep HTTP status fallback.
  }

  return new BanyanApiError(response.status, code, message, details);
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
  fetchImpl: typeof fetch = fetch,
): Promise<T> {
  const response = await fetchImpl(url, {
    ...init,
    credentials: "omit",
    cache: "no-store",
  });
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as T;
}

export async function pairExtension(
  baseUrl: string,
  code: string,
  version?: string,
  fetchImpl: typeof fetch = fetch,
): Promise<PairedOut> {
  const normalizedCode = code.trim().toUpperCase().replace(/\s+/g, "");
  const body: { code: string; version?: string } = { code: normalizedCode };
  if (version) {
    body.version = version.slice(0, 40);
  }
  return requestJson<PairedOut>(
    `${baseUrl}${API_PREFIX}/pair`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    fetchImpl,
  );
}

export async function claimTasks(
  baseUrl: string,
  credential: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ExtensionTaskOut[]> {
  return requestJson<ExtensionTaskOut[]>(
    `${baseUrl}${API_PREFIX}/tasks`,
    {
      method: "GET",
      headers: { Authorization: `Bearer ${credential}` },
    },
    fetchImpl,
  );
}

export async function fetchTaskMedia(
  baseUrl: string,
  credential: string,
  taskId: string,
  index: number,
  fetchImpl: typeof fetch = fetch,
): Promise<Response> {
  const response = await fetchImpl(
    `${baseUrl}${API_PREFIX}/tasks/${encodeURIComponent(taskId)}/media/${index}`,
    {
      method: "GET",
      headers: { Authorization: `Bearer ${credential}` },
      credentials: "omit",
      cache: "no-store",
    },
  );
  if (!response.ok) {
    throw await parseError(response);
  }
  return response;
}

export async function reportTaskFilled(
  baseUrl: string,
  credential: string,
  taskId: string,
  body: { unfilled: readonly ExtensionField[]; tab_url?: string | null },
  fetchImpl: typeof fetch = fetch,
): Promise<ExtensionTaskOut> {
  const tabUrl = body.tab_url ? body.tab_url.slice(0, 1000) : null;
  return requestJson<ExtensionTaskOut>(
    `${baseUrl}${API_PREFIX}/tasks/${encodeURIComponent(taskId)}/filled`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credential}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        unfilled: body.unfilled.slice(0, 20),
        tab_url: tabUrl,
      }),
    },
    fetchImpl,
  );
}

export async function reportTaskFailed(
  baseUrl: string,
  credential: string,
  taskId: string,
  error: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ExtensionTaskOut> {
  const safeError = (error.trim() || "Unknown prefill error").slice(0, 500);
  return requestJson<ExtensionTaskOut>(
    `${baseUrl}${API_PREFIX}/tasks/${encodeURIComponent(taskId)}/failed`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credential}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ error: safeError }),
    },
    fetchImpl,
  );
}

export async function reportTaskPublished(
  baseUrl: string,
  credential: string,
  taskId: string,
  postUrl: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ExtensionTaskOut> {
  return requestJson<ExtensionTaskOut>(
    `${baseUrl}${API_PREFIX}/tasks/${encodeURIComponent(taskId)}/published`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credential}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ post_url: postUrl.slice(0, 1000) }),
    },
    fetchImpl,
  );
}
