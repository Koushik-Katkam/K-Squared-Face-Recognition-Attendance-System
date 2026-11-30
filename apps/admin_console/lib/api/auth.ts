import { getApiBase, setStoredUser } from "./client";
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
