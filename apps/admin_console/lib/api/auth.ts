import { getApiBase, requestApiOrThrow, setStoredUser } from "./client";
import { purgeAdminSession } from "../session";
import type { LoginResponse } from "./types";

async function authenticateWithEndpoint(
  endpoint: string,
  payload: Record<string, unknown>,
  remember: boolean
): Promise<LoginResponse | null> {
  try {
    const res = await fetch(`${getApiBase()}${endpoint}?remember=${remember ? "1" : "0"}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return null;

    const json = await res.json();
    const data = json && typeof json === "object" && "data" in json ? json.data : json;
    if (data && data.user_id) {
      const loginData = data as LoginResponse;
      setStoredUser(
        {
          user_id: loginData.user_id,
          email: loginData.email,
          role: loginData.role,
          department_id: loginData.department_id,
        },
        remember
      );
      return loginData;
    }
    return null;
  } catch (error) {
    console.warn(`Authentication failure (${endpoint}):`, error);
    return null;
  }
}

export async function login(
  email: string,
  password: string,
  remember: boolean = false
): Promise<LoginResponse | null> {
  return authenticateWithEndpoint("/auth/login", { email, password }, remember);
}

export async function loginWithFirebase(
  firebaseIdToken: string,
  remember: boolean = false
): Promise<LoginResponse | null> {
  return authenticateWithEndpoint("/auth/firebase", { id_token: firebaseIdToken }, remember);
}

export async function refreshApiToken(): Promise<boolean> {
  try {
    const response = await fetch(`${getApiBase()}/auth/refresh`, { method: "POST" });
    if (response.status === 401) logout();
    return response.ok;
  } catch {
    return false;
  }
}

function logout(): void {
  setStoredUser(null);
  purgeAdminSession();
}

export async function logoutApi(): Promise<void> {
  try {
    await fetch(`${getApiBase()}/auth/logout`, { method: "POST" });
  } catch {
    // Clear the local profile even if the connection is interrupted.
  } finally {
    logout();
  }
}

export interface AccountSession {
  id: string;
  created_at: string;
  last_refreshed_at: string;
  expires_at: string;
  current: boolean;
}

export interface ManagedAccount {
  id: string;
  email: string;
  role: string;
}

export interface AccountCode {
  code: string;
  expires_at: string;
}

export function getAccountSessions(accountId?: string): Promise<AccountSession[]> {
  const path = accountId ? `/auth/users/${encodeURIComponent(accountId)}/sessions` : "/auth/sessions";
  return requestApiOrThrow(path, { fallbackError: "Could not load sessions" });
}

export function revokeAccountSession(sessionId: string, accountId?: string, reason?: string) {
  const path = `/sessions/${encodeURIComponent(sessionId)}`;
  return requestApiOrThrow(
    accountId ? `/auth/users/${encodeURIComponent(accountId)}${path}/revoke` : `/auth${path}`,
    accountId ? { method: "POST", body: JSON.stringify({ reason }) } : { method: "DELETE" },
  );
}

export function findManagedAccount(email: string): Promise<ManagedAccount> {
  return requestApiOrThrow(`/auth/managed-account?email=${encodeURIComponent(email)}`, {
    fallbackError: "Could not find that account",
  });
}

export function issueAccountCode(path: string, input: FormData): Promise<AccountCode> {
  return requestApiOrThrow(`/auth${path}`, {
    method: "POST", body: JSON.stringify(Object.fromEntries(input)),
    fallbackError: "Could not issue the code",
  });
}

export function redeemAccountCode(input: FormData) {
  return requestApiOrThrow("/auth/account-code/redeem", {
    method: "POST", body: JSON.stringify(Object.fromEntries(input)),
    fallbackError: "Could not redeem the code",
  });
}
