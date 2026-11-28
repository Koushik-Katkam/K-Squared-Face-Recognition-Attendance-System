/**
 * Core HTTP transport, token storage, and error unwrapping utilities for K² FRS Admin Console.
 */
import type { StoredAuthUser } from "./types";

const DEFAULT_REMOTE_API =
  process.env.NEXT_PUBLIC_API_URL ||
  (process.env.NODE_ENV === "development" ? "http://localhost:8000/api/v1" : "/api/v1");

export const AUTH_TOKEN_KEY = "kucet_frs_auth_token";
export const AUTH_USER_KEY = "kucet_frs_auth_user";

let inMemoryToken: string | null = null;
let inMemoryUser: StoredAuthUser | null = null;

export function getApiBase(): string {
  if (typeof window === "undefined") {
    const internalBase = process.env.BACKEND_INTERNAL_URL || process.env.INTERNAL_API_URL;
    if (internalBase) {
      const normalized = internalBase.replace(/\/$/, "");
      return normalized.endsWith("/api/v1") ? normalized : `${normalized}/api/v1`;
    }
  }
  if (process.env.NEXT_PUBLIC_API_URL) {
    return process.env.NEXT_PUBLIC_API_URL;
  }
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (process.env.NODE_ENV === "development" && (host === "localhost" || host === "127.0.0.1")) {
      return "http://localhost:8000/api/v1";
    }
  }
  return DEFAULT_REMOTE_API;
}

export function getAuthToken(): string | null {
  if (typeof window !== "undefined") {
    try {
      return localStorage.getItem(AUTH_TOKEN_KEY) || sessionStorage.getItem(AUTH_TOKEN_KEY) || inMemoryToken;
    } catch {
      return inMemoryToken;
    }
  }
  return inMemoryToken;
}

export function setAuthToken(token: string | null, remember: boolean = false): void {
  inMemoryToken = token;
  if (typeof window !== "undefined") {
    try {
      if (token) {
        if (remember) {
          localStorage.setItem(AUTH_TOKEN_KEY, token);
        } else {
          sessionStorage.setItem(AUTH_TOKEN_KEY, token);
        }
      } else {
        localStorage.removeItem(AUTH_TOKEN_KEY);
        sessionStorage.removeItem(AUTH_TOKEN_KEY);
      }
    } catch {
      // Storage access blocked or unavailable
    }
  }
}

export function getStoredUser(): StoredAuthUser | null {
  if (typeof window !== "undefined") {
    try {
      const raw = localStorage.getItem(AUTH_USER_KEY) || sessionStorage.getItem(AUTH_USER_KEY);
      if (raw) {
        return JSON.parse(raw) as StoredAuthUser;
      }
    } catch {
      return inMemoryUser;
    }
  }
  return inMemoryUser;
}

export function setStoredUser(user: StoredAuthUser | null, remember: boolean = false): void {
  inMemoryUser = user;
  if (typeof window !== "undefined") {
    try {
      if (user) {
        const serialized = JSON.stringify(user);
        if (remember) {
          localStorage.setItem(AUTH_USER_KEY, serialized);
        } else {
          sessionStorage.setItem(AUTH_USER_KEY, serialized);
        }
      } else {
        localStorage.removeItem(AUTH_USER_KEY);
        sessionStorage.removeItem(AUTH_USER_KEY);
      }
    } catch {
      // Storage access blocked or unavailable
    }
  }
}

export function extractErrorMessage(body: any, fallback: string): string {
  if (!body) return fallback;
  if (body.error && typeof body.error.message === "string" && body.error.message.trim()) {
    return body.error.message;
  }
  if (typeof body.detail === "string" && body.detail.trim()) {
    return body.detail;
  }
  if (Array.isArray(body.detail) && body.detail.length > 0) {
    const first = body.detail[0];
    return typeof first === "string" ? first : first?.msg || JSON.stringify(first);
  }
  if (typeof body.message === "string" && body.message.trim()) {
    return body.message;
  }
  return fallback;
}

export function buildHeaders(options?: RequestInit, requireToken: boolean = false): Record<string, string> {
  const token = getAuthToken();
  if (requireToken && !token) {
    throw new Error("Authentication required: Please sign in as an administrator.");
  }

  const headers: Record<string, string> = {
    ...((options?.headers as Record<string, string>) || {}),
  };

  if (typeof FormData !== "undefined" && options?.body instanceof FormData) {
    delete headers["Content-Type"];
  } else if (!headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  if (token && !headers["Authorization"]) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

export async function fetchFromApi<T>(endpoint: string, options?: RequestInit): Promise<T | null> {
  try {
    const base = getApiBase();
    if (typeof window === "undefined" && base.startsWith("/")) {
      return null;
    }
    const headers = buildHeaders(options, false);
    const token = getAuthToken();
    const fetchOptions: RequestInit = {
      ...options,
      headers,
      signal:
        options?.signal ??
        (typeof AbortSignal !== "undefined" && "timeout" in AbortSignal ? AbortSignal.timeout(5000) : undefined),
    };
    if (token) {
      fetchOptions.cache = "no-store";
    }

    const res = await fetch(`${base}${endpoint}`, fetchOptions);
    if (!res.ok) {
      return null;
    }

    const json = await res.json();
    if (json && typeof json === "object" && "data" in json) {
      return json.data as T;
    }
    return json as T;
  } catch (error: any) {
    const msg = error?.cause?.code || error?.message || String(error);
    if (process.env.NODE_ENV === "development") {
      console.warn(`[API Error] ${endpoint} unreachable or failed: ${msg}`);
    }
    return null;
  }
}

export async function requestApiOrThrow<T>(
  endpoint: string,
  options: RequestInit & { requireAuth?: boolean; clearOn401?: boolean; fallbackError?: string }
): Promise<T> {
  const { requireAuth = false, clearOn401 = false, fallbackError = "Request failed", ...fetchOpts } = options;
  const headers = buildHeaders(fetchOpts, requireAuth);
  const res = await fetch(`${getApiBase()}${endpoint}`, {
    ...fetchOpts,
    headers,
  });

  const body = await res.json().catch(() => null);
  if (!res.ok) {
    if (clearOn401 && res.status === 401) {
      setAuthToken(null);
    }
    throw new Error(extractErrorMessage(body, `${fallbackError} (HTTP ${res.status})`));
  }

  if (body && typeof body === "object" && "data" in body) {
    return body.data as T;
  }
  return body as T;
}
