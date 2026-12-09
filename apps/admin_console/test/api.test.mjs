import test from "node:test";
import assert from "node:assert/strict";
import {
  buildHeaders,
  extractErrorMessage,
  fetchFromApi,
  getApiBase,
  getStoredUser,
  requestApiOrThrow,
  setStoredUser,
} from "../lib/api/client.ts";

test("buildHeaders enforces auth when required and strips Content-Type for FormData", () => {
  setStoredUser(null);
  assert.throws(
    () => buildHeaders(undefined, true),
    /Authentication required/,
  );

  setStoredUser({
    id: "usr-1",
    email: "admin@kucet.ac.in",
    full_name: "Admin User",
    role: "ADMIN",
  });
  const headers = buildHeaders({
    headers: { "X-Correlation-ID": "corr-unit-test-123" },
  }, true);
  assert.equal(headers["Content-Type"], "application/json");
  assert.equal(headers["X-Correlation-ID"], "corr-unit-test-123");
  assert.equal(getStoredUser()?.id, "usr-1");

  const fd = new FormData();
  const fdHeaders = buildHeaders({
    body: fd,
    headers: { "Content-Type": "multipart/form-data", "X-Test": "1" },
  });
  assert.equal("Content-Type" in fdHeaders, false);
  assert.equal(fdHeaders["X-Test"], "1");
  setStoredUser(null);
});

test("extractErrorMessage unwraps structured backend error shapes", () => {
  assert.equal(
    extractErrorMessage({ error: { message: "Explicit API error" } }, "Fallback"),
    "Explicit API error",
  );
  assert.equal(
    extractErrorMessage({ detail: "FastAPI string detail" }, "Fallback"),
    "FastAPI string detail",
  );
  assert.equal(
    extractErrorMessage({ detail: [{ msg: "Validation failed" }] }, "Fallback"),
    "Validation failed",
  );
  assert.equal(
    extractErrorMessage(null, "Fallback message"),
    "Fallback message",
  );
});

test("fetchFromApi and requestApiOrThrow unwrap real response envelopes and fail closed on HTTP errors", async () => {
  const prevBackend = process.env.BACKEND_INTERNAL_URL;
  const prevFetch = globalThis.fetch;
  process.env.BACKEND_INTERNAL_URL = "https://api.example.test";
  assert.equal(getApiBase(), "https://api.example.test/api/v1");

  try {
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          data: { id: "DEP-CSE", name: "Computer Science" },
          correlation_id: "corr-456",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );

    const unwrapped = await fetchFromApi("/departments/DEP-CSE");
    assert.deepEqual(unwrapped, { id: "DEP-CSE", name: "Computer Science" });

    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({ error: { message: "Session revoked" } }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      );

    setStoredUser({
      id: "usr-2",
      email: "faculty@kucet.ac.in",
      full_name: "Faculty",
      role: "FACULTY",
    });
    await assert.rejects(
      () =>
        requestApiOrThrow("/sessions", {
          requireAuth: true,
          clearOn401: true,
          fallbackError: "Request failed",
        }),
      /Session revoked/,
    );
    assert.equal(getStoredUser(), null);
  } finally {
    globalThis.fetch = prevFetch;
    if (prevBackend === undefined) {
      delete process.env.BACKEND_INTERNAL_URL;
    } else {
      process.env.BACKEND_INTERNAL_URL = prevBackend;
    }
    setStoredUser(null);
  }
});
