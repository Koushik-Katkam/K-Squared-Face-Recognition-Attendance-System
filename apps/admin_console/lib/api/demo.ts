import { fetchFromApi, requestApiOrThrow } from "./client";
import type { DemoAnalysisResponse, DemoEnrolledStudentSummary } from "./types";

export async function getDemoEnrolledStudents(departmentCode?: string): Promise<DemoEnrolledStudentSummary[] | null> {
  const query =
    departmentCode && departmentCode !== "ALL"
      ? `?department_code=${encodeURIComponent(departmentCode)}`
      : "";
  return fetchFromApi<DemoEnrolledStudentSummary[]>(`/demo/enrolled-students${query}`);
}

export async function analyzeDemoPhoto(
  file: File,
  matchThreshold: number = 0.46,
  marginThreshold: number = 0.1,
  blurThreshold: number = 50.0,
  departmentCode?: string
): Promise<DemoAnalysisResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("match_threshold", matchThreshold.toString());
  formData.append("margin_threshold", marginThreshold.toString());
  formData.append("blur_threshold", blurThreshold.toString());
  if (departmentCode && departmentCode !== "ALL") {
    formData.append("department_code", departmentCode);
  }

  return requestApiOrThrow<DemoAnalysisResponse>("/demo/analyze", {
    method: "POST",
    body: formData,
    fallbackError: "Inference failed",
  });
}
