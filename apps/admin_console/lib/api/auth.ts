import { getApiBase, getAuthToken, setAuthToken, setStoredUser } from "./client";
import { purgeAdminSession } from "../session";
import type { LoginResponse } from "./types";

async function authenticateWithEndpoint(
  endpoint: string,
  payload: Record<string, unknown>,
  remember: boolean
): Promise<LoginResponse | null> {
  try {
    const res = await fetch(`${getApiBase()}${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return null;

    const json = await res.json();
    const data = json && typeof json === "object" && "data" in json ? json.data : json;
    if (data && data.access_token) {
      const loginData = data as LoginResponse;
      setAuthToken(loginData.access_token, remember);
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
    const token = getAuthToken();
    if (!token) return false;
    const res = await fetch(`${getApiBase()}/auth/refresh`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
    });
    if (!res.ok) return false;
    const json = await res.json();
    const data = json && typeof json === "object" && "data" in json ? json.data : json;
    if (data && data.access_token) {
      setAuthToken(data.access_token);
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

export function logout(): void {
  setAuthToken(null);
  setStoredUser(null);
  purgeAdminSession();
}

export async function logoutApi(): Promise<void> {
  try {
    const token = getAuthToken();
    if (token) {
      await fetch(`${getApiBase()}/auth/logout`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
      });
    }
  } catch {
    // Session cleanup continues regardless
  } finally {
    logout();
  }
}
