import type { Connection } from "./connection";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

let current: Connection | null = null;

export function setConnection(connection: Connection | null): void {
  current = connection;
}

export function connection(): Connection | null {
  return current;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (!current) throw new ApiError(0, "offline", "The relay service is not connected.");
  const headers: Record<string, string> = { Authorization: `Bearer ${current.token}` };
  const init: RequestInit = { method, headers };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let response: Response;
  try {
    response = await fetch(current.url + path, init);
  } catch {
    throw new ApiError(0, "offline", "The relay service does not answer.");
  }
  const data = (await response.json().catch(() => null)) as { error?: { code: string; message: string } } | null;
  if (!response.ok) {
    throw new ApiError(response.status, data?.error?.code ?? "unknown", data?.error?.message ?? `The relay service answered ${response.status}.`);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body: unknown = {}) => request<T>("POST", path, body),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, body),
  delete: <T>(path: string) => request<T>("DELETE", path),
};

export const enc = encodeURIComponent;

export function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
