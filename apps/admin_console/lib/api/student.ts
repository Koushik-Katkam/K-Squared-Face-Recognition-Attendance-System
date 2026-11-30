import { fetchFromApi, getApiBase, requestApiOrThrow } from "./client";
import type { AttendanceAppealItem, StudentAttendanceItem, StudentProfile } from "./types";

export function getStudentAttendanceExportUrl(): string {
  return `${getApiBase()}/student/me/attendance/export`;
}

export async function getMyConsentStatus(): Promise<{
  student_id: string;
  roll_number: string;
  biometric_consent_active: boolean;
  profile_version?: number | null;
  embedding_namespace?: string | null;
  alternative_roll_call_required: boolean;
} | null> {
  return fetchFromApi("/student/me/consent");
}

export async function getStudentProfile(): Promise<StudentProfile | null> {
  return fetchFromApi<StudentProfile>("/student/me");
}

export async function getStudentAttendanceSummary(): Promise<StudentAttendanceItem[] | null> {
  return fetchFromApi<StudentAttendanceItem[]>("/student/me/attendance");
}

export async function getStudentOfferingLedger(offeringId: string): Promise<any | null> {
  return fetchFromApi<any>(`/student/me/attendance/offerings/${offeringId}`);
}

export async function submitStudentAppeal(
  sessionId: string,
  unitId: string,
  reason: string
): Promise<AttendanceAppealItem> {
  return requestApiOrThrow<AttendanceAppealItem>("/student/me/appeals", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId, unit_id: unitId, reason }),
    fallbackError: "Failed to submit appeal",
  });
}

export async function getStudentAppeals(): Promise<AttendanceAppealItem[] | null> {
  return fetchFromApi<AttendanceAppealItem[]>("/student/me/appeals");
}

export async function getAllAppeals(): Promise<AttendanceAppealItem[] | null> {
  return fetchFromApi<AttendanceAppealItem[]>("/student/appeals/all");
}

export async function reviewAppeal(
  appealId: string,
  approved: boolean,
  reviewNotes: string
): Promise<AttendanceAppealItem> {
  return requestApiOrThrow<AttendanceAppealItem>(`/student/appeals/${appealId}/review`, {
    method: "POST",
    body: JSON.stringify({ approved, review_notes: reviewNotes }),
    fallbackError: "Failed to review appeal",
  });
}

export interface StudentDataCorrectionItem {
  id: string;
  student_id: string;
  field_name: string;
  current_value?: string | null;
  requested_value: string;
  reason: string;
  status: string;
  review_notes?: string | null;
  created_at: string;
}

export async function listMyDataCorrections(): Promise<StudentDataCorrectionItem[] | null> {
  return fetchFromApi<StudentDataCorrectionItem[]>("/student/me/data-correction-requests");
}

export async function requestStudentDataCorrection(
  fieldName: string,
  requestedValue: string,
  reason: string
): Promise<any> {
  return requestApiOrThrow(`/student/me/data-correction-request`, {
    method: "POST",
    body: JSON.stringify({ field_name: fieldName, requested_value: requestedValue, reason }),
    fallbackError: "Failed to submit data correction request",
  });
}

export async function reviewStudentDataCorrection(
  requestId: string,
  approved: boolean,
  reviewNotes: string
): Promise<any> {
  return fetchFromApi(`/student/data-corrections/${requestId}/review`, {
    method: "POST",
    body: JSON.stringify({ approved, review_notes: reviewNotes }),
  });
}
