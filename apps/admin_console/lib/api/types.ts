/**
 * Shared TypeScript interfaces for the K² FRS Admin Console API Client.
 */

export interface StoredAuthUser {
  user_id: string;
  email: string;
  role: string;
  department_id?: string | null;
}

export interface LoginResponse {
  token_type: string;
  expires_in_minutes: number;
  user_id: string;
  role: string;
  email: string;
  department_id?: string | null;
}

export interface ReadinessTelemetry {
  status?: string;
  api_status?: string;
  database?: string;
  worker_queue?: string;
  model_registry?: {
    detector_approved?: boolean;
    recognizer_approved?: boolean;
  };
}

export interface StudentListItem {
  id: string;
  roll_number: string;
  full_name: string;
  institutional_email?: string;
  department_id: string;
  current_term: string;
  status: string;
  consent_signed: boolean;
  enrollment_date: string;
}

export interface StudentAttendanceStat {
  student_id: string;
  roll_number: string;
  full_name: string;
  attended_conducted_units: number;
  eligible_conducted_units: number;
  attendance_percent: number | null;
}

export interface OfferingAttendanceAnalytics {
  offering_id: string;
  total_sessions: number;
  total_conducted_units: number;
  student_stats: StudentAttendanceStat[];
}

export interface AuditEventItem {
  id: string;
  timestamp: string;
  actor_id: string;
  actor_role: string;
  action: string;
  resource_id: string;
  reason: string;
  transaction_hash: string;
}

export interface StudentConsentStatusItem {
  student_id: string;
  roll_number: string;
  full_name: string;
  biometric_consent_active: boolean;
  profile_version?: number;
  embedding_namespace?: string;
  alternative_roll_call_required: boolean;
}

export interface GovernanceSummary {
  total_students: number;
  students_with_biometric_consent: number;
  students_withheld_consent: number;
  consent_compliance_percentage: number;
  total_captured_frames: number;
  active_unpurged_frames: number;
  purged_frames: number;
  disk_usage_bytes: number;
  disk_usage_mb: number;
  retention_policy_days: number;
}

export interface BiometricDeletionSummary {
  pending_count: number;
  confirmed_count: number;
  failed_count: number;
  total_records: number;
}

export interface PurgeResult {
  purged_frames_count: number;
  freed_bytes: number;
  retention_days: number;
  audit_event_id: string;
  executed_at: string;
}

export interface ReceiptVerificationResult {
  session_id: string;
  is_valid: boolean;
  signature_valid: boolean;
  ledger_integrity_valid: boolean;
  computed_signature: string;
  stored_signature: string;
  audit_ledger_hash: string;
  computed_ledger_hash: string;
  verified_at: string;
  detail: string;
}

export interface DepartmentItem {
  id: string;
  code: string;
  name: string;
  created_at: string;
}

export interface CohortItem {
  id: string;
  department_id: string;
  name: string;
  admission_year: number;
  graduation_year: number;
  is_active: boolean;
}

export interface TermItem {
  id: string;
  academic_year_id: string;
  term_type: string;
  start_date: string;
  end_date: string;
  is_active: boolean;
}

export interface SubjectOfferingItem {
  id: string;
  subject_id: string;
  term_id: string;
  cohort_id: string;
  section: string;
  planned_units_default: number;
  is_active: boolean;
  subject_code?: string;
  subject_name?: string;
  cohort_name?: string;
}

export interface AuthorizedClassGroupItem {
  id: string;
  offering_id: string;
  group_name: string;
  is_active: boolean;
  member_cohort_ids: string[];
}

export interface FacultyAssignmentItem {
  id: string;
  faculty_id: string;
  offering_id: string;
  class_group_id?: string;
  role: string;
  is_active: boolean;
  start_date: string;
  end_date: string;
}

export interface EnrollmentSubmissionItem {
  id: string;
  roll_number: string;
  full_name: string;
  institutional_email: string;
  department: string;
  academic_year: string;
  cohort_id?: string;
  status: "PENDING_REVIEW" | "RECAPTURE_REQUIRED" | "APPROVED" | "REJECTED" | "WITHDRAWN";
  consent_acknowledged: boolean;
  rejection_reason?: string;
  photo_sha256: string;
  photo_storage_path?: string;
  reviewed_by_user_id?: string;
  reviewed_at?: string;
  created_at: string;
}

export interface DashboardRecentSessionItem {
  session_id: string;
  subject_code: string;
  subject_name: string;
  cohort: string;
  faculty: string;
  conducted_units: number;
  present_count: number;
  total_enrolled: number;
  attendance_percent: string;
  receipt_hash: string;
  timestamp: string;
}

export interface AdminDashboardMetrics {
  total_enrolled_students: number;
  total_active_offerings: number;
  pending_submissions_count: number;
  finalized_sessions_count: number;
  conducted_units_today: number;
  active_departments_count: number;
  active_cohorts_count: number;
  recent_sessions: DashboardRecentSessionItem[];
  system_readiness: string;
}

export interface StudentProfile {
  id: string;
  roll_number: string;
  full_name: string;
  institutional_email?: string;
  cohort_name: string;
  department_name: string;
  department_code: string;
  academic_year: string;
}

export interface StudentAttendanceItem {
  offering_id: string;
  subject_code: string;
  subject_name: string;
  section: string;
  total_sessions: number;
  eligible_conducted_units: number;
  attended_conducted_units: number;
  attendance_percent: number | null;
  eligibility_status: string;
}

export interface AttendanceAppealItem {
  id: string;
  student_id: string;
  session_id: string;
  unit_id: string;
  reason: string;
  evidence_path?: string;
  status: "PENDING" | "APPROVED" | "REJECTED";
  review_notes?: string;
  reviewed_at?: string;
  created_at: string;
}

export interface DemoFaceBox {
  face_index: number;
  box: [number, number, number, number];
  detection_score: number;
  quality_score: number;
  quality_reason: string;
  face_crop_base64: string;
  status: "MATCHED" | "UNKNOWN_VISITOR" | "AMBIGUOUS" | "QUALITY_REJECTED" | string;
  attendance_granted: boolean;
  student_id?: string | null;
  roll_number?: string | null;
  full_name?: string | null;
  similarity_score: number;
  margin: number;
  reference_photo_base64?: string | null;
  color_hex: string;
  badge_label: string;
}

export interface DemoStudentResult {
  student_id: string;
  roll_number: string;
  full_name: string;
  attendance_granted: boolean;
  status: "PRESENT" | "ABSENT" | string;
  similarity_score?: number | null;
  face_crop_base64?: string | null;
  reference_photo_base64?: string | null;
  face_width_px?: number | null;
  face_height_px?: number | null;
  effective_threshold?: number | null;
  department_code?: string | null;
  academic_year?: number | null;
  cohort_name?: string | null;
}

export interface DemoEnrolledStudentSummary {
  student_id: string;
  roll_number: string;
  full_name: string;
  is_active: boolean;
  has_reference_photo: boolean;
  photo_url?: string;
  department_code?: string | null;
  academic_year?: number | null;
  cohort_name?: string | null;
  cohort_mode?: string | null;
}

export interface DemoAnalysisResponse {
  total_detected_faces: number;
  total_enrolled_students: number;
  present_count: number;
  absent_count: number;
  unknown_count: number;
  image_width?: number;
  image_height?: number;
  department_filter?: string | null;
  academic_year_filter?: number | null;
  cohort_mode_filter?: string | null;
  detected_faces: DemoFaceBox[];
  attendance_granted: DemoStudentResult[];
  attendance_not_granted: DemoStudentResult[];
  unidentified_faces: DemoFaceBox[];
}

export interface RealtimeEvent<T = any> {
  event_id: string;
  event_type: string;
  timestamp: string;
  channel: string;
  payload: T;
}
