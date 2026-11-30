import { fetchFromApi } from "./client";
import type {
  AuditEventItem,
  GovernanceSummary,
  BiometricDeletionSummary,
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

export async function getBiometricDeletionSummary(): Promise<BiometricDeletionSummary | null> {
  return fetchFromApi<BiometricDeletionSummary>("/governance/biometric-deletions/summary");
}

export async function processBiometricDeletions(limit: number = 50): Promise<{ processed: number; confirmed: number; failed: number } | null> {
  return fetchFromApi<{ processed: number; confirmed: number; failed: number }>("/governance/biometric-deletions/process", {
    method: "POST",
    body: JSON.stringify({ limit }),
  });
}

export interface SloObjectiveItem {
  id: string;
  name: string;
  description: string;
  time_window_days: number;
  target_percentage: number;
  error_budget_percentage: number;
  current_performance: number | null;
  total_events: number;
  bad_events: number;
  remaining_budget_percentage: number | null;
  is_breached: boolean;
  status: "NO_DATA" | "PASSING" | "BREACHED";
}

export interface SloOverviewResponse {
  timestamp_utc: string;
  scope: string;
  total_slos: number;
  measured_slos: number;
  breached_slos: number;
  overall_health: "NO_DATA" | "HEALTHY" | "ERROR_BUDGET_EXHAUSTED";
  objectives: SloObjectiveItem[];
}

export interface DeadLetterJobItem {
  id: string;
  session_id: string;
  frame_id: string;
  attempt_count: number;
  max_attempts: number;
  error_message: string;
  created_at: string | null;
  updated_at: string | null;
}

export async function getSloOverview(): Promise<SloOverviewResponse | null> {
  return fetchFromApi<SloOverviewResponse>("/health/slos");
}

export async function getCircuitBreakersStatus(): Promise<Record<string, any> | null> {
  return fetchFromApi<Record<string, any>>("/health/circuit-breakers");
}

export async function getDeadLetterJobs(limit: number = 50): Promise<DeadLetterJobItem[] | null> {
  return fetchFromApi<DeadLetterJobItem[]>(`/health/queue/dead-letter?limit=${limit}`);
}

export async function retryDeadLetterJob(jobId: string): Promise<{ job_id: string; status: string; attempt_count: number } | null> {
  return fetchFromApi(`/health/queue/dead-letter/${jobId}/retry`, {
    method: "POST",
  });
}

