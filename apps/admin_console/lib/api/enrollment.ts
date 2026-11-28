import { extractErrorMessage, fetchFromApi, getApiBase, requestApiOrThrow } from "./client";
import type { AdminDashboardMetrics, EnrollmentSubmissionItem } from "./types";

export async function submitStudentEnrollment(formData: FormData): Promise<EnrollmentSubmissionItem> {
  const url = `${getApiBase()}/enrollment/submit`;
  try {
    const res = await fetch(url, {
      method: "POST",
      body: formData,
    });
    const body = await res.json().catch(() => null);
    if (!res.ok) {
      throw new Error(extractErrorMessage(body, `Submission failed with status HTTP ${res.status}.`));
    }
    return body.data;
  } catch (err: unknown) {
    if (err instanceof TypeError && err.message.toLowerCase().includes("fetch")) {
      throw new Error("Unable to reach the enrollment server. Please check backend connectivity.");
    }
    throw err;
  }
}

export async function getEnrollmentSubmissions(
  statusFilter?: string,
  search?: string
): Promise<EnrollmentSubmissionItem[] | null> {
  const params = new URLSearchParams();
  if (statusFilter) params.append("status_filter", statusFilter);
  if (search) params.append("search", search);
  const qs = params.toString() ? `?${params.toString()}` : "";
  return fetchFromApi<EnrollmentSubmissionItem[]>(`/enrollment/submissions${qs}`);
}

export async function getEnrollmentSubmission(id: string): Promise<EnrollmentSubmissionItem | null> {
  return fetchFromApi<EnrollmentSubmissionItem>(`/enrollment/submissions/${id}`);
}

export function getSubmissionPhotoUrl(id: string, storagePath?: string): string {
  if (storagePath && (storagePath.startsWith("http://") || storagePath.startsWith("https://"))) {
    return storagePath;
  }
  return `${getApiBase()}/enrollment/submissions/${id}/photo`;
}

export async function approveEnrollmentSubmission(id: string): Promise<EnrollmentSubmissionItem> {
  return requestApiOrThrow<EnrollmentSubmissionItem>(`/enrollment/submissions/${id}/approve`, {
    method: "POST",
    requireAuth: true,
    clearOn401: true,
    fallbackError: "Approval failed",
  });
}

export async function rejectEnrollmentSubmission(id: string, reason: string): Promise<EnrollmentSubmissionItem> {
  return requestApiOrThrow<EnrollmentSubmissionItem>(`/enrollment/submissions/${id}/reject`, {
    method: "POST",
    requireAuth: true,
    clearOn401: true,
    body: JSON.stringify({ reason }),
    fallbackError: "Rejection failed",
  });
}

export async function requestRecaptureEnrollmentSubmission(
  id: string,
  reason: string
): Promise<EnrollmentSubmissionItem> {
  return requestApiOrThrow<EnrollmentSubmissionItem>(`/enrollment/submissions/${id}/recapture`, {
    method: "POST",
    requireAuth: true,
    clearOn401: true,
    body: JSON.stringify({ reason }),
    fallbackError: "Recapture request failed",
  });
}

export async function getAdminDashboardMetrics(): Promise<AdminDashboardMetrics | null> {
  return fetchFromApi<AdminDashboardMetrics>("/enrollment/dashboard/stats");
}
