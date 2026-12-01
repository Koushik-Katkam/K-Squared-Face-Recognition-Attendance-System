import { extractErrorMessage, getApiBase, requestApiOrThrow, setStoredUser } from "./client";
import { purgeAdminSession } from "../session";
import type { LoginResponse } from "./types";

export class AuthenticatorSignInError extends Error {
  constructor(message: string, readonly requestCode: boolean) {
    super(message);
  }
}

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
    if (!res.ok) {
      const errorBody = await res.json().catch(() => null);
      const reason = errorBody?.error?.reason_code;
      const requestCode = reason === "MFA_CODE_REQUIRED" || reason === "MFA_CODE_INVALID";
      if (requestCode || reason === "MFA_ENROLLMENT_REQUIRED" || reason === "MFA_CREDENTIAL_UNAVAILABLE") {
        const fallback = requestCode ? "Enter an authenticator or recovery code." : "Contact your institution for authenticator access.";
        throw new AuthenticatorSignInError(extractErrorMessage(errorBody, fallback), requestCode);
      }
      return null;
    }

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
    if (error instanceof AuthenticatorSignInError) throw error;
    console.warn(`Authentication failure (${endpoint}):`, error);
    return null;
  }
}

export async function login(
  email: string,
  password: string,
  remember: boolean = false,
  oneTimeCode?: string,
): Promise<LoginResponse | null> {
  return authenticateWithEndpoint("/auth/login", {
    email, password, ...(oneTimeCode?.trim() && { one_time_code: oneTimeCode.trim() }),
  }, remember);
}

export async function loginWithFirebase(
  firebaseIdToken: string,
  remember: boolean = false,
  oneTimeCode?: string,
): Promise<LoginResponse | null> {
  return authenticateWithEndpoint("/auth/firebase", {
    id_token: firebaseIdToken, ...(oneTimeCode?.trim() && { one_time_code: oneTimeCode.trim() }),
  }, remember);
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

export function changeAccountPassword(currentPassword: string, newPassword: string) {
  return requestApiOrThrow("/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    fallbackError: "Could not change the password",
  });
}

export interface AuthenticatorStatus {
  available: boolean;
  enrolled: boolean;
  required: boolean;
}

export interface AuthenticatorSetup {
  setup_key: string;
  expires_at: string;
}

interface AuthenticatorRecoveryCodes {
  recovery_codes: string[];
}

export function getAuthenticatorStatus(): Promise<AuthenticatorStatus> {
  return requestApiOrThrow("/auth/mfa/status", { fallbackError: "Could not load authenticator settings" });
}

export function startAuthenticatorSetup(input: FormData): Promise<AuthenticatorSetup> {
  return requestApiOrThrow("/auth/mfa/setup", {
    method: "POST", body: JSON.stringify(Object.fromEntries(input)),
    fallbackError: "Could not start authenticator setup",
  });
}

export function saveAuthenticatorCodes(
  action: "confirm" | "recovery-codes", input: FormData,
): Promise<AuthenticatorRecoveryCodes> {
  return requestApiOrThrow(`/auth/mfa/${action}`, {
    method: "POST", body: JSON.stringify(Object.fromEntries(input)),
    fallbackError: "Could not save authenticator recovery codes",
  });
}
