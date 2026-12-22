/** Fetch wrapper: same-origin cookies, CSRF double-submit, one transparent refresh on 401. */

export class ApiError extends Error {
  constructor(public status: number, message: string, public fields: Record<string, string> = {}) {
    super(message);
  }
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|; )decibreath_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

async function raw(path: string, init: RequestInit = {}): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (method !== "GET" && method !== "HEAD") headers.set("x-csrf-token", csrfToken());
  if (init.body && !(init.body instanceof FormData) && !headers.has("content-type")) headers.set("content-type", "application/json");
  return fetch(`/api/v1${path}`, { ...init, headers, credentials: "same-origin" });
}

/** Sign-in sets the readable CSRF cookie next to the http-only session cookies, with the refresh
 * token's lifetime, and sign-out clears it. Without it there is no session to ask about or renew,
 * so signed-out visitors make no /auth/me or /auth/refresh calls (and see no 401s in the console). */
export function hasSessionHint(): boolean {
  return csrfToken() !== "";
}

let refreshing: Promise<boolean> | null = null;

async function refresh(): Promise<boolean> {
  refreshing ??= raw("/auth/refresh", { method: "POST" }).then((r) => r.ok).finally(() => setTimeout(() => (refreshing = null), 0));
  return refreshing;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res = await raw(path, init);
  if (res.status === 401 && hasSessionHint() && !/^\/auth\/(refresh|login|register|logout)/.test(path)) {
    if (await refresh()) res = await raw(path, init);
  }
  if (!res.ok) {
    let message = res.statusText;
    const fields: Record<string, string> = {};
    try {
      const body = await res.json();
      const detail = body.detail;
      message = typeof detail === "string" ? detail : detail?.detail ?? message;
      for (const e of body.errors ?? detail?.errors ?? []) fields[e.field] = e.message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message, fields);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body instanceof FormData ? body : JSON.stringify(body ?? {}) });
export const patch = <T>(path: string, body: unknown) => api<T>(path, { method: "PATCH", body: JSON.stringify(body) });
export const del = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "DELETE", body: body ? JSON.stringify(body) : undefined });
