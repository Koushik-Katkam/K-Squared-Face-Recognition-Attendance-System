import { fetchFromApi, getApiBase, requestApiOrThrow } from "./client";
import type {
  AuthorizedClassGroupItem,
  CohortItem,
  DepartmentItem,
  FacultyAssignmentItem,
  OfferingAttendanceAnalytics,
  StudentListItem,
  SubjectOfferingItem,
  TermItem,
} from "./types";

export async function getStudents(): Promise<StudentListItem[] | null> {
  return fetchFromApi<StudentListItem[]>("/academic/students");
}

export async function updateStudent(
  studentId: string,
  data: {
    full_name?: string;
    roll_number?: string;
    institutional_email?: string;
    department_code?: string;
    academic_year?: string;
    status?: string;
  }
): Promise<StudentListItem | null> {
  return fetchFromApi<StudentListItem>(`/academic/students/${studentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function updateStudentPhoto(
  studentId: string,
  file: File
): Promise<{ success: boolean; message: string; cloudinary_photo_url: string; models_enrolled: string[] } | null> {
  const formData = new FormData();
  formData.append("photo", file);
  return requestApiOrThrow(`/academic/students/${studentId}/photo`, {
    method: "POST",
    body: formData,
    fallbackError: "Failed to upload student photo",
  });
}

export async function deleteStudent(studentId: string): Promise<{ success: boolean; message: string } | null> {
  return requestApiOrThrow(`/academic/students/${studentId}`, {
    method: "DELETE",
    fallbackError: "Failed to delete student",
  });
}

export async function deleteStudentPhoto(
  studentId: string
): Promise<{ success: boolean; message: string; profiles_deleted: number } | null> {
  return requestApiOrThrow(`/academic/students/${studentId}/photo`, {
    method: "DELETE",
    fallbackError: "Failed to purge student photo",
  });
}

export async function getOfferingAnalytics(offeringId: string): Promise<OfferingAttendanceAnalytics | null> {
  return fetchFromApi<OfferingAttendanceAnalytics>(`/offerings/${offeringId}/analytics`);
}

export async function getDepartments(): Promise<DepartmentItem[] | null> {
  return fetchFromApi<DepartmentItem[]>("/academic/departments");
}

export async function getCohorts(): Promise<CohortItem[] | null> {
  return fetchFromApi<CohortItem[]>("/academic/cohorts");
}

export async function getTerms(): Promise<TermItem[] | null> {
  return fetchFromApi<TermItem[]>("/academic/terms");
}

export async function getOfferings(): Promise<SubjectOfferingItem[] | null> {
  return fetchFromApi<SubjectOfferingItem[]>("/academic/offerings");
}

export async function getAuthorizedGroups(): Promise<AuthorizedClassGroupItem[] | null> {
  return fetchFromApi<AuthorizedClassGroupItem[]>("/academic/groups");
}

export async function getFacultyAssignments(): Promise<FacultyAssignmentItem[] | null> {
  return fetchFromApi<FacultyAssignmentItem[]>("/academic/faculty-assignments");
}

export async function createDepartment(code: string, name: string): Promise<DepartmentItem> {
  return requestApiOrThrow<DepartmentItem>("/academic/departments", {
    method: "POST",
    body: JSON.stringify({ code, name }),
    fallbackError: "Failed to create department",
  });
}

export async function createCohort(
  departmentId: string,
  name: string,
  admissionYear: number,
  graduationYear: number
): Promise<CohortItem> {
  return requestApiOrThrow<CohortItem>("/academic/cohorts", {
    method: "POST",
    body: JSON.stringify({
      department_id: departmentId,
      name,
      admission_year: admissionYear,
      graduation_year: graduationYear,
    }),
    fallbackError: "Failed to create cohort",
  });
}

export async function createTerm(
  academicYearId: string,
  termType: string,
  startDate: string,
  endDate: string
): Promise<TermItem> {
  return requestApiOrThrow<TermItem>("/academic/terms", {
    method: "POST",
    body: JSON.stringify({
      academic_year_id: academicYearId,
      term_type: termType,
      start_date: startDate,
      end_date: endDate,
    }),
    fallbackError: "Failed to create term",
  });
}

export async function createSubject(
  code: string,
  name: string,
  departmentId: string,
  credits: number = 3
): Promise<any> {
  return requestApiOrThrow("/academic/subjects", {
    method: "POST",
    body: JSON.stringify({ code, name, department_id: departmentId, credits }),
    fallbackError: "Failed to create subject",
  });
}

export async function createOffering(
  subjectId: string,
  termId: string,
  primaryCohortId: string,
  section: string = "A"
): Promise<SubjectOfferingItem> {
  return requestApiOrThrow<SubjectOfferingItem>("/academic/offerings", {
    method: "POST",
    body: JSON.stringify({
      subject_id: subjectId,
      term_id: termId,
      primary_cohort_id: primaryCohortId,
      section,
    }),
    fallbackError: "Failed to create offering",
  });
}

export async function assignFaculty(
  facultyId: string,
  offeringId: string,
  startDate: string,
  endDate: string
): Promise<FacultyAssignmentItem> {
  return requestApiOrThrow<FacultyAssignmentItem>("/academic/faculty-assignments", {
    method: "POST",
    body: JSON.stringify({
      faculty_id: facultyId,
      offering_id: offeringId,
      start_date: startDate,
      end_date: endDate,
    }),
    fallbackError: "Failed to assign faculty",
  });
}

export async function updateFacultyAssignment(
  assignmentId: string,
  payload: { start_date?: string; end_date?: string; is_active?: boolean }
): Promise<FacultyAssignmentItem> {
  return requestApiOrThrow<FacultyAssignmentItem>(`/academic/faculty-assignments/${assignmentId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
    fallbackError: "Failed to update faculty assignment window",
  });
}

export async function importStudentsCsv(
  file: File
): Promise<{ imported_count: number; skipped_count: number; errors: string[] }> {
  const formData = new FormData();
  formData.append("file", file);
  return requestApiOrThrow("/academic/import/students/csv", {
    method: "POST",
    body: formData,
    fallbackError: "CSV import failed",
  });
}

export async function updateDepartment(id: string, data: { name?: string; is_active?: boolean }): Promise<any> {
  return fetchFromApi(`/academic/departments/${id}`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export async function updateCohort(
  id: string,
  data: { name?: string; admission_year?: number; graduation_year?: number; is_active?: boolean }
): Promise<any> {
  return fetchFromApi(`/academic/cohorts/${id}`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export async function updateSubject(
  id: string,
  data: { code?: string; name?: string; credits?: number }
): Promise<any> {
  return fetchFromApi(`/academic/subjects/${id}`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export async function updateOffering(id: string, data: { section?: string; is_active?: boolean }): Promise<any> {
  return fetchFromApi(`/academic/offerings/${id}`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export async function updateStudentLifecycle(id: string, status: string, reason: string): Promise<any> {
  return fetchFromApi(`/academic/students/${id}/lifecycle`, {
    method: "PATCH",
    body: JSON.stringify({ status, reason }),
  });
}

export async function rolloverCohort(fromCohortId: string, toCohortId: string, reason: string): Promise<any> {
  return fetchFromApi(`/academic/cohorts/rollover`, {
    method: "POST",
    body: JSON.stringify({ from_cohort_id: fromCohortId, to_cohort_id: toCohortId, reason }),
  });
}

export function getOfferingAttendanceExportUrl(offeringId: string): string {
  return `${getApiBase()}/offerings/${offeringId}/export/csv`;
}

export function getOfferingAttendanceXlsxExportUrl(offeringId: string): string {
  return `${getApiBase()}/offerings/${offeringId}/export/xlsx`;
}

export function getOfferingCorrectionsExportUrl(offeringId: string): string {
  return `${getApiBase()}/offerings/${offeringId}/corrections/export/csv`;
}

export async function getFacultyDirectory(): Promise<any[] | null> {
  return fetchFromApi<any[]>("/academic/faculty");
}

export async function listTimetableSlots(offeringId?: string): Promise<any[] | null> {
  const qs = offeringId ? `?offering_id=${encodeURIComponent(offeringId)}` : "";
  return fetchFromApi<any[]>(`/academic/timetable${qs}`);
}

export async function createTimetableSlot(payload: {
  offering_id: string;
  faculty_id: string;
  day_of_week: number;
  start_time: string;
  end_time: string;
  room_code: string;
}): Promise<any> {
  return fetchFromApi("/academic/timetable", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listFacultySubstitutions(): Promise<any[] | null> {
  return fetchFromApi<any[]>("/academic/substitutions");
}

export async function createFacultySubstitution(payload: {
  offering_id: string;
  original_faculty_id: string;
  substitute_faculty_id: string;
  substitution_date: string;
  reason: string;
}): Promise<any> {
  return fetchFromApi("/academic/substitutions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listTimetableExceptions(): Promise<any[] | null> {
  return fetchFromApi<any[]>("/academic/timetable-exceptions");
}

export async function createTimetableException(payload: {
  offering_id: string;
  exception_date: string;
  exception_type: "CANCELLED" | "RESCHEDULED";
  rescheduled_date?: string;
  rescheduled_start_time?: string;
  rescheduled_end_time?: string;
  rescheduled_room_code?: string;
  reason: string;
}): Promise<any> {
  return requestApiOrThrow("/academic/timetable-exceptions", {
    method: "POST",
    fallbackError: "Could not save the schedule change",
    body: JSON.stringify(payload),
  });
}

export async function setTermStatus(termId: string, active: boolean, reason: string): Promise<TermItem> {
  return requestApiOrThrow<TermItem>(`/academic/terms/${encodeURIComponent(termId)}`, {
    method: "PUT",
    body: JSON.stringify({ is_active: active, status_reason: reason }),
    fallbackError: "Could not update semester status",
  });
}
