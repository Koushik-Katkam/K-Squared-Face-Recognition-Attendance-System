import { fetchFromApi, requestApiOrThrow } from "./client";
import type { DemoAnalysisResponse, DemoEnrolledStudentSummary } from "./types";

export interface DemoModelOption {
  id: string;
  name: string;
  short_name: string;
  dimension: number;
  detector: string;
  recognizer: string;
  default_threshold: number;
  default_margin_threshold: number;
  namespace: string;
  badge: string;
  description: string;
}

export interface DemoModelsResponse {
  active_model_id: string;
  models: DemoModelOption[];
}

export async function getDemoModels(): Promise<DemoModelsResponse | null> {
  return fetchFromApi<DemoModelsResponse>("/demo/models");
}

export async function selectDemoModel(modelId: string): Promise<DemoModelsResponse> {
  return requestApiOrThrow<DemoModelsResponse>("/demo/models/select", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_id: modelId }),
    fallbackError: "Failed to switch active recognition model",
  });
}

export async function getDemoEnrolledStudents(
  departmentCode?: string,
  academicYear?: number | "ALL",
  cohortMode?: string,
  modelId?: string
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
  if (modelId) {
    params.append("model_id", modelId);
  }
  const query = params.toString() ? `?${params.toString()}` : "";
  return fetchFromApi<DemoEnrolledStudentSummary[]>(`/demo/enrolled-students${query}`);
}

export async function analyzeDemoPhoto(
  file: File,
  matchThreshold: number = 0.363,
  marginThreshold: number = 0.1,
  blurThreshold: number = 25.0,
  departmentCode?: string,
  academicYear?: number | "ALL",
  cohortMode?: string,
  modelId?: string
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
  if (modelId) {
    formData.append("model_id", modelId);
  }

  return requestApiOrThrow<DemoAnalysisResponse>("/demo/analyze", {
    method: "POST",
    body: formData,
    fallbackError: "Inference failed",
  });
}
