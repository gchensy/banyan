/**
 * The one HTTP client for the backend (docs/10 §10). Paths are relative, so the browser is always
 * same-origin: in production the backend serves this UI and the API on one port; in development
 * `pnpm dev` rewrites /api/* to it (next.config.ts). There is no other base URL to configure.
 *
 * Request and response types come from `api-types.ts`, generated from the backend's OpenAPI
 * (`pnpm gen:api`); do not hand-write them.
 */

import type { components } from "./api-types";
import type { MessageKey } from "./i18n/messages";

export const API_BASE = "/api/v1";

export type Schemas = components["schemas"];

/** The backend's error envelope (docs/09 §1): `{"error": {"code", "message", "details"}}`. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type Json = Record<string, unknown> | unknown[];

export interface RequestOptions {
  method?: string;
  body?: Json | FormData;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

/** Methods the backend lets through without a CSRF token (docs/09 §1). */
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
const CSRF_COOKIE = "banyan_csrf";

/**
 * The session's CSRF token, from the readable cookie the backend sets at sign-in (the session cookie
 * itself is HttpOnly). Read at request time, never cached: it changes with every sign-in.
 */
function csrfToken(): string | undefined {
  for (const part of document.cookie.split(";")) {
    const [name, ...value] = part.trim().split("=");
    if (name === CSRF_COOKIE) return decodeURIComponent(value.join("="));
  }
  return undefined;
}

/**
 * Cookie-authenticated requests that change state echo the CSRF cookie in `X-CSRF-Token`, or the
 * backend answers 403 CSRF_FAILED. A request with its own `Authorization` carries no ambient
 * credentials and needs none (docs/09 §1, "鉴权").
 */
function csrfHeader(method: string, headers: Record<string, string> | undefined): Record<string, string> {
  if (SAFE_METHODS.has(method)) return {};
  if (headers && Object.keys(headers).some((name) => name.toLowerCase() === "authorization")) return {};
  const token = csrfToken();
  return token ? { "X-CSRF-Token": token } : {};
}

/**
 * Called when a request comes back 401 UNAUTHENTICATED: the session expired or was ended elsewhere.
 * The auth gate listens and sends the person to /login; a wrong password at sign-in is
 * INVALID_CREDENTIALS and does not count.
 */
const unauthenticatedListeners = new Set<() => void>();

export function onUnauthenticated(listener: () => void): () => void {
  unauthenticatedListeners.add(listener);
  return () => unauthenticatedListeners.delete(listener);
}

function parseError(status: number, statusText: string, payload: unknown): ApiError {
  const error = (payload as { error?: { code?: unknown; message?: unknown; details?: unknown } } | null)?.error;
  if (error && typeof error.code === "string") {
    return new ApiError(status, error.code, typeof error.message === "string" ? error.message : statusText, error.details);
  }
  // A proxied request to a backend that is down comes back as a bare 5xx without the envelope.
  return new ApiError(status, status >= 500 ? "NETWORK" : "UNKNOWN", statusText);
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, signal } = options;
  const form = body instanceof FormData;
  const method = (options.method ?? (body ? "POST" : "GET")).toUpperCase();
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      credentials: "same-origin",
      signal,
      headers: {
        Accept: "application/json",
        // The browser sets the multipart boundary itself.
        ...(body && !form ? { "Content-Type": "application/json" } : {}),
        ...csrfHeader(method, options.headers),
        ...options.headers,
      },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "NETWORK", "Network error");
  }
  if (response.status === 204) return undefined as T;
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = parseError(response.status, response.statusText, payload);
    if (error.code === "UNAUTHENTICATED") unauthenticatedListeners.forEach((listener) => listener());
    throw error;
  }
  return payload as T;
}

/**
 * A multipart upload with progress, for files that take a while (videos). `fetch` cannot report
 * upload progress, so this one request goes through XMLHttpRequest, with the same CSRF header, error
 * envelope and 401 handling as `api()`. Resolves with the status too: the material upload answers
 * 201 for a new file and 200 for one already in the library.
 */
export function apiUpload<T>(
  path: string,
  form: FormData,
  { onProgress, signal }: { onProgress?: (fraction: number) => void; signal?: AbortSignal } = {},
): Promise<{ status: number; data: T }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}${path}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("Accept", "application/json");
    for (const [name, value] of Object.entries(csrfHeader("POST", undefined))) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      let payload: unknown = null;
      try {
        payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        // A proxy's HTML error page: handled as a bare status below.
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve({ status: xhr.status, data: payload as T });
        return;
      }
      const error = parseError(xhr.status, xhr.statusText, payload);
      if (error.code === "UNAUTHENTICATED") unauthenticatedListeners.forEach((listener) => listener());
      reject(error);
    };
    xhr.onerror = () => reject(new ApiError(0, "NETWORK", "Network error"));
    xhr.onabort = () => reject(new DOMException("Aborted", "AbortError"));
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}

/** `?a=1&b=x` from the values that are set; empty strings, null and undefined are left out. Arrays repeat the key. */
export function searchParams(
  values: Record<string, string | number | boolean | readonly string[] | null | undefined>,
): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(values)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== "") params.append(name, item);
      }
      continue;
    }
    params.set(name, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

/**
 * Download an authenticated file (e.g. weekly report Markdown or analytics CSV) via fetch + Blob
 * with `credentials: "include"`, so cookies work cleanly in both Web and Electron Desktop without
 * navigating the document away on error.
 */
export async function apiDownload(
  path: string,
  fallbackFilename: string,
  { signal }: { signal?: AbortSignal } = {},
): Promise<string> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: "GET",
      credentials: "include",
      signal,
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "NETWORK", "Network error");
  }
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null);
    const error = parseError(response.status, response.statusText, payload);
    if (error.code === "UNAUTHENTICATED") unauthenticatedListeners.forEach((listener) => listener());
    throw error;
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = disposition.match(/filename="([^"]+)"/i) ?? disposition.match(/filename=([^;\s]+)/i);
  const rawName = (match?.[1] ? match[1].trim() : "").replace(/^["']|["']$/g, "");
  const filename = rawName && !/[\\/]/.test(rawName) ? rawName : fallbackFilename;
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
  return filename;
}

/**
 * Same-origin URL of a stored file, for `<img>`, `<video>` and download links. The session cookie
 * goes along like on any same-origin request, so there is no public link (docs/09 §4).
 */
export function materialFileUrl(id: string, variant?: "thumb"): string {
  return `${API_BASE}/materials/${encodeURIComponent(id)}/file${variant ? `?variant=${variant}` : ""}`;
}

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string;

interface FieldError {
  field?: unknown;
}

/**
 * The person-facing text for a failed request: the translation of its error code if there is one
 * (`errors.<CODE>`), else the backend's own message. INVALID_REQUEST names the fields at fault.
 */
export function errorMessage(error: unknown, t: Translate): string {
  if (!(error instanceof ApiError)) return t("errors.UNKNOWN");
  if (error.code === "INVALID_REQUEST" && Array.isArray(error.details)) {
    const fields = [
      ...new Set(
        (error.details as FieldError[])
          .map((detail) => (typeof detail.field === "string" ? detail.field.split(".")[0] : ""))
          .filter(Boolean),
      ),
    ];
    if (fields.length) {
      const names = fields.map((field) => {
        const key = `fields.${field}` as MessageKey;
        const name = t(key);
        return name === key ? field : name;
      });
      return t("errors.INVALID_REQUEST_FIELDS", { fields: names.join(t("common.listSeparator")) });
    }
  }
  const key = `errors.${error.code}` as MessageKey;
  const text = t(key, detailVars(error.details));
  return text === key ? error.message || t("errors.UNKNOWN") : text;
}

/** Numbers from an error's details, for messages like "at most {max_mb} MB" or "in {minutes} min". */
function detailVars(details: unknown): Record<string, string | number> {
  if (!details || typeof details !== "object" || Array.isArray(details)) return {};
  const vars: Record<string, string | number> = {};
  for (const [name, value] of Object.entries(details)) {
    if (typeof value === "number" || typeof value === "string") vars[name] = value;
  }
  if (typeof vars.max_bytes === "number") vars.max_mb = Math.round(vars.max_bytes / (1024 * 1024));
  if (typeof vars.retry_after === "number") vars.minutes = Math.max(1, Math.ceil(vars.retry_after / 60));
  if (typeof vars.retry_after_s === "number") vars.minutes = Math.max(1, Math.ceil(vars.retry_after_s / 60));
  return vars;
}
