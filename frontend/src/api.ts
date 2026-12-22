export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number, public details?: unknown) {
    super(message);
  }
}

export async function api<T>(method: string, path: string, body?: unknown, once = false): Promise<T> {
  const headers: Record<string, string> = {};
  const isForm = body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (once) headers["Idempotency-Key"] = crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
  const init: RequestInit = { method, headers, body: isForm ? body : body === undefined ? undefined : JSON.stringify(body) };
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, init);
  } catch {
    try {
      // One retry for a dropped connection, only when repeating the request is safe.
      if (!once && method !== "GET") throw new Error();
      res = await fetch(`/api/v1${path}`, init);
    } catch {
      throw new ApiError("OFFLINE", "The server cannot be reached. Check that CrowdSafe is running.", 0);
    }
  }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new ApiError(data?.code ?? "HTTP_ERROR", data?.message ?? `Request failed (${res.status}).`, res.status, data?.details);
  return data as T;
}

export const get = <T>(p: string) => api<T>("GET", p);
export const post = <T>(p: string, b: unknown = {}, once = false) => api<T>("POST", p, b, once);
export const put = <T>(p: string, b: unknown) => api<T>("PUT", p, b);
export const patch = <T>(p: string, b: unknown, once = false) => api<T>("PATCH", p, b, once);
export const del = <T>(p: string) => api<T>("DELETE", p);
