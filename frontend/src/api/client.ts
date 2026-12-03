import { token, useStore } from "@/lib/store";

export const BASE = "/api/v1";

export class ApiError extends Error {
  code: string; status: number; details: any; traceId?: string;
  constructor(status: number, code: string, message: string, details: any, traceId?: string) {
    super(message);
    this.status = status; this.code = code; this.details = details; this.traceId = traceId;
  }
  /** field -> message map from VALIDATION_ERROR details */
  get fields(): Record<string, string> {
    const out: Record<string, string> = {};
    for (const f of this.details?.fields ?? []) out[String(f.field).replace(/^body\./, "")] = f.message;
    return out;
  }
}

type Q = Record<string, string | number | boolean | undefined | null | string[]>;
export interface Opts { query?: Q; body?: unknown; headers?: Record<string, string>; form?: FormData; signal?: AbortSignal; noAuth?: boolean; raw?: boolean }

export function qs(q?: Q): string {
  if (!q) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => p.append(k, x));
    else p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

let refreshing: Promise<boolean> | null = null;
let stepUpHandler: ((challengeId: string) => Promise<string | null>) | null = null;
let onSignedOut: (() => void) | null = null;
export const setStepUpHandler = (h: typeof stepUpHandler) => { stepUpHandler = h; };
export const setSignedOutHandler = (h: typeof onSignedOut) => { onSignedOut = h; };

async function parseError(r: Response): Promise<ApiError> {
  let body: any = null;
  try { body = await r.json(); } catch { /* not json */ }
  const e = body?.error;
  return new ApiError(r.status, e?.code ?? "INTERNAL", e?.message ?? `Request failed (${r.status})`, e?.details ?? {}, e?.trace_id);
}

/** Exchanges the refresh cookie for a new access token; used on page load and when the access token expires. */
export async function refreshSession(): Promise<boolean> {
  if (refreshing) return refreshing;
  refreshing = (async () => {
    try {
      const r = await fetch(`${BASE}/auth/refresh`, { method: "POST", credentials: "include", headers: { "X-Requested-With": "XMLHttpRequest" } });
      if (!r.ok) return false;
      const d = await r.json();
      const { applySessionPayload } = await import("@/lib/session");
      await applySessionPayload(d);
      return true;
    } catch { return false; } finally { setTimeout(() => { refreshing = null; }, 0); }
  })();
  return refreshing;
}

export async function request<T = any>(method: string, path: string, o: Opts = {}, retry = true, stepUp?: string): Promise<T> {
  const headers: Record<string, string> = { ...(o.headers ?? {}) };
  const t = token();
  if (t && !o.noAuth) headers["Authorization"] = `Bearer ${t}`;
  if (stepUp) headers["X-Step-Up-Token"] = stepUp;
  let body: BodyInit | undefined;
  if (o.form) body = o.form;
  else if (o.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(o.body); }
  const r = await fetch(`${BASE}${path}${qs(o.query)}`, { method, headers, body, credentials: "include", signal: o.signal });
  if (r.ok) {
    if (o.raw) return r as unknown as T;
    if (r.status === 204) return undefined as T;
    const ct = r.headers.get("content-type") ?? "";
    return (ct.includes("json") ? await r.json() : await r.text()) as T;
  }
  const err = await parseError(r);
  if (err.status === 401 && retry && !o.noAuth) {
    if (err.code === "STEP_UP_REQUIRED" && stepUpHandler) {
      const tok = await stepUpHandler(err.details?.challenge_id);
      if (tok) return request<T>(method, path, o, false, tok);
    } else if (["SESSION_EXPIRED", "UNAUTHENTICATED"].includes(err.code)) {
      if (await refreshSession()) return request<T>(method, path, o, false, stepUp);
      useStore.getState().setSession(null);
      onSignedOut?.();
    }
  }
  throw err;
}

export const api = {
  get: <T = any>(p: string, query?: Q, o: Opts = {}) => request<T>("GET", p, { ...o, query }),
  post: <T = any>(p: string, body?: unknown, o: Opts = {}) => request<T>("POST", p, { ...o, body: body ?? {} }),
  put: <T = any>(p: string, body?: unknown, o: Opts = {}) => request<T>("PUT", p, { ...o, body: body ?? {} }),
  patch: <T = any>(p: string, body?: unknown, o: Opts = {}) => request<T>("PATCH", p, { ...o, body: body ?? {} }),
  del: <T = any>(p: string, query?: Q) => request<T>("DELETE", p, { query }),
  upload: <T = any>(p: string, form: FormData) => request<T>("POST", p, { form }),
  /** fetch a binary response with auth, returning an object URL (images, PDFs) */
  blobUrl: async (p: string, query?: Q): Promise<string> => {
    const r = await request<Response>("GET", p, { query, raw: true });
    return URL.createObjectURL(await r.blob());
  },
  /** POST a body and save the binary response (ZIP of statements) */
  downloadPost: async (p: string, body: unknown, filename: string): Promise<void> => {
    const r = await request<Response>("POST", p, { body, raw: true });
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  },
  /** download a file with auth and trigger the browser's save dialog */
  download: async (p: string, filename: string, query?: Q): Promise<void> => {
    const r = await request<Response>("GET", p, { query, raw: true });
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  },
};
