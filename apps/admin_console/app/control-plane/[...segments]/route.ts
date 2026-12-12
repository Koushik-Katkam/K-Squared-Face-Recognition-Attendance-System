import { isIP } from "node:net";
import { NextRequest, NextResponse } from "next/server";

const SESSION_COOKIE = "frs_web_session";
const PERSIST_COOKIE = "frs_web_session_persistent";
const SAFE_METHODS = new Set(["GET", "HEAD"]);
const SESSION_ENDPOINTS = new Set(["auth/login", "auth/firebase", "auth/refresh"]);

function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  const fetchSite = request.headers.get("sec-fetch-site");
  if (!origin || !host || (fetchSite && fetchSite !== "same-origin")) return false;
  try {
    const expectedProtocol = request.headers.get("x-forwarded-proto") || request.nextUrl.protocol.slice(0, -1);
    return new URL(origin).origin === `${expectedProtocol}://${host}`;
  } catch {
    return false;
  }
}

function clearSession(response: NextResponse): NextResponse {
  response.cookies.delete(SESSION_COOKIE);
  response.cookies.delete(PERSIST_COOKIE);
  return response;
}

async function proxy(request: NextRequest, context: { params: Promise<{ segments: string[] }> }) {
  const { segments } = await context.params;
  if (segments.some((segment) => !/^[\w-][\w.-]*$/.test(segment))) {
    return NextResponse.json({ detail: "Invalid API path" }, { status: 400 });
  }
  if (!SAFE_METHODS.has(request.method) && !sameOrigin(request)) {
    return NextResponse.json({ detail: "Invalid request origin" }, { status: 403 });
  }

  const path = segments.join("/");
  const backend = process.env.BACKEND_INTERNAL_URL || process.env.INTERNAL_API_URL
    || process.env.NEXT_PUBLIC_API_URL;
  const root = backend?.startsWith("http")
    ? backend.replace(/\/$/, "").replace(/\/api\/v1$/, "")
    : "http://127.0.0.1:8000";
  const target = new URL(`${root}/api/v1/${path}`);
  target.search = request.nextUrl.search;
  const headers = new Headers();
  for (const name of ["content-type", "accept", "last-event-id", "range", "idempotency-key", "if-none-match"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  // Caddy overwrites this header and the production Next.js port is loopback-only.
  const clientIp = request.headers.get("x-real-ip");
  if (process.env.FRS_WEB_TRUST_PROXY === "true" && clientIp && isIP(clientIp)) {
    headers.set("x-forwarded-for", clientIp);
  }
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  const usesStreamTicket = path === "events/stream" && target.searchParams.has("ticket");
  if (token && !usesStreamTicket && path !== "auth/login" && path !== "auth/firebase") {
    headers.set("authorization", `Bearer ${token}`);
  }

  // Bound every non-streaming upstream call: without a deadline a hung
  // backend holds the browser/admin request open indefinitely. The SSE
  // stream (events/stream) is exempt — it is intentionally long-lived and
  // still honours the client-disconnect signal.
  const isStream = path === "events/stream";
  const signal = isStream
    ? request.signal
    : AbortSignal.any([request.signal, AbortSignal.timeout(15_000)]);

  let upstream: Response;
  try {
    const options: RequestInit & { duplex?: "half" } = {
      method: request.method,
      headers,
      cache: "no-store",
      redirect: "manual",
      signal,
      ...(request.body && { body: request.body, duplex: "half" }),
    };
    upstream = await fetch(target, options);
  } catch {
    const unavailable = NextResponse.json({ detail: "Control plane unavailable" }, { status: 502 });
    return path === "auth/logout" ? clearSession(unavailable) : unavailable;
  }

  if (request.method === "POST" && SESSION_ENDPOINTS.has(path) && upstream.ok) {
    const envelope = await upstream.json();
    const { access_token, ...profile } = envelope.data ?? {};
    if (typeof access_token !== "string") {
      return NextResponse.json({ detail: "Invalid authentication response" }, { status: 502 });
    }
    const persistent = path === "auth/refresh"
      ? request.cookies.get(PERSIST_COOKIE)?.value === "1"
      : request.nextUrl.searchParams.get("remember") === "1";
    const response = NextResponse.json({ ...envelope, data: profile }, {
      headers: { "Cache-Control": "no-store" },
    });
    const cookieOptions = {
      httpOnly: true,
      secure: process.env.NODE_ENV === "production",
      sameSite: "lax" as const,
      path: "/",
      ...(persistent ? { maxAge: Math.max(0, Number(profile.expires_in_minutes) * 60 || 0) } : {}),
    };
    response.cookies.set(SESSION_COOKIE, access_token, cookieOptions);
    response.cookies.set(PERSIST_COOKIE, persistent ? "1" : "0", cookieOptions);
    return response;
  }

  const responseHeaders = new Headers({ "cache-control": "no-store" });
  for (const name of [
    "content-type", "content-disposition", "content-range", "location", "retry-after",
    "x-export-sha256", "x-export-generated-at", "x-correlation-id",
  ]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  const response = new NextResponse(upstream.body, { status: upstream.status, headers: responseHeaders });
  return path === "auth/logout" || (path === "auth/refresh" && upstream.status === 401)
    ? clearSession(response) : response;
}

export { proxy as GET, proxy as HEAD, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
