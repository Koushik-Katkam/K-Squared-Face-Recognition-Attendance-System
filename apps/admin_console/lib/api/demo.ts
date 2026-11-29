import { fetchFromApi, requestApiOrThrow } from "./client";
import type { DemoAnalysisResponse, DemoEnrolledStudentSummary } from "./types";

export async function getDemoEnrolledStudents(
  departmentCode?: string,
  academicYear?: number | "ALL",
  cohortMode?: string
): Promise<DemoEnrolledStudentSummary[] | null> {
  const params = new URLSearchParams();
  if (departmentCode && departmentCode !== "ALL") {
    params.append("department_code", departmentCode);
  }
  if (academicYear && academicYear !== "ALL") {
    params.append("academic_year", academicYear.toString());
  }
  if (cohortMode && cohortMode !== "ALL") {
    params.append("cohort_mode", cohortMode.toLowerCase());
  }
  const query = params.toString() ? `?${params.toString()}` : "";
  return fetchFromApi<DemoEnrolledStudentSummary[]>(`/demo/enrolled-students${query}`);
}

export async function analyzeDemoPhoto(
  file: File,
  matchThreshold: number = 0.46,
  marginThreshold: number = 0.1,
  blurThreshold: number = 50.0,
  departmentCode?: string,
  academicYear?: number | "ALL",
  cohortMode?: string
): Promise<DemoAnalysisResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("match_threshold", matchThreshold.toString());
  formData.append("margin_threshold", marginThreshold.toString());
  formData.append("blur_threshold", blurThreshold.toString());
  if (departmentCode && departmentCode !== "ALL") {
    formData.append("department_code", departmentCode);
  }
  if (academicYear && academicYear !== "ALL") {
    formData.append("academic_year", academicYear.toString());
  }
  if (cohortMode && cohortMode !== "ALL") {
    formData.append("cohort_mode", cohortMode.toLowerCase());
  }

  return requestApiOrThrow<DemoAnalysisResponse>("/demo/analyze", {
    method: "POST",
    body: formData,
    fallbackError: "Inference failed",
  });
}
