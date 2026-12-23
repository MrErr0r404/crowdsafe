export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number, public details?: unknown) {
    super(message);
  }
}

/** One retry for a dropped connection, only when repeating the request is safe. */
async function send(url: string, init: RequestInit, repeatable: boolean): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch {
    if (repeatable) try { return await fetch(url, init); } catch { /* still offline */ }
    throw new ApiError("OFFLINE", "The server cannot be reached. Check that CrowdSafe is running.", 0);
  }
}

function request(method: string, body: unknown, once: boolean): RequestInit {
  const headers: Record<string, string> = {};
  if (once) headers["Idempotency-Key"] = crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
  if (body === undefined || body instanceof FormData) return { method, headers, body };
  headers["Content-Type"] = "application/json";
  return { method, headers, body: JSON.stringify(body) };
}

export async function api<T>(method: string, path: string, body?: unknown, once = false): Promise<T> {
  const res = await send(`/api/v1${path}`, request(method, body, once), once || method === "GET");
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new ApiError(data?.code ?? "HTTP_ERROR", data?.message ?? `Request failed (${res.status}).`, res.status, data?.details);
  return data as T;
}

export const get = <T>(p: string) => api<T>("GET", p);
export const post = <T>(p: string, b: unknown = {}, once = false) => api<T>("POST", p, b, once);
export const put = <T>(p: string, b: unknown) => api<T>("PUT", p, b);
export const patch = <T>(p: string, b: unknown, once = false) => api<T>("PATCH", p, b, once);
export const del = <T>(p: string) => api<T>("DELETE", p);
