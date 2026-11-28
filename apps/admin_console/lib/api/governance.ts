import { fetchFromApi } from "./client";
import type {
  AuditEventItem,
  GovernanceSummary,
  PurgeResult,
  ReadinessTelemetry,
  ReceiptVerificationResult,
  StudentConsentStatusItem,
} from "./types";

export async function getSystemReadiness(): Promise<ReadinessTelemetry | null> {
  return fetchFromApi<ReadinessTelemetry>("/health/readiness");
}

export async function getGovernanceSummary(): Promise<GovernanceSummary | null> {
  return fetchFromApi<GovernanceSummary>("/governance/status");
}

export async function executePurge(retentionDays: number = 7, sessionId?: string): Promise<PurgeResult | null> {
  return fetchFromApi<PurgeResult>("/governance/purge", {
    method: "POST",
    body: JSON.stringify({
      retention_days: retentionDays,
      session_id: sessionId || null,
    }),
  });
}

export async function toggleBiometricConsent(
  studentId: string,
  consentActive: boolean,
  reason: string = "Consent preference updated via Admin Console"
): Promise<StudentConsentStatusItem | null> {
  return fetchFromApi<StudentConsentStatusItem>("/governance/consent", {
    method: "POST",
    body: JSON.stringify({
      student_id: studentId,
      consent_active: consentActive,
      reason,
    }),
  });
}

export async function verifyReceipt(sessionId: string): Promise<ReceiptVerificationResult | null> {
  return fetchFromApi<ReceiptVerificationResult>(`/sessions/${sessionId}/receipt/verify`, {
    method: "POST",
  });
}

export async function getAuditEvents(): Promise<AuditEventItem[] | null> {
  return fetchFromApi<AuditEventItem[]>("/audit/events");
}
