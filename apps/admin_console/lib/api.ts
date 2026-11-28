/**
 * Canonical API Client barrel re-exporting modular domain clients.
 * Preserves `@/lib/api` imports while separating auth, academic, enrollment,
 * governance, student portal, demo inference, and realtime SSE modules.
 */

export * from "./api/types";
export * from "./api/client";
export * from "./api/auth";
export * from "./api/academic";
export * from "./api/enrollment";
export * from "./api/governance";
export * from "./api/student";
export * from "./api/demo";
export * from "./api/events";
