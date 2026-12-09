# Student Enrollment & Biometric Gallery Flow
**K² FRS Architecture Documentation**  
*Status: IMPLEMENTED & VERIFIED*

---

## 1. Overview & Architectural Principles

The Student Enrollment and Biometric Gallery system governs student onboarding, explicit DPDP consent tracking, EXIF-sanitized portrait storage, multi-model biometric template extraction, and durable right-to-be-forgotten deletion workflows.

### Core Invariants
1. **Zero Synthetic Identities:** Production/staging enrollment paths reject mock or synthetic feature vectors.
2. **Fail-Closed Quality & Consent Gating:** Blurry, occluded, or multi-face photos are rejected or flagged (`RECAPTURE_REQUIRED`). Biometric promotion requires active DPDP consent (`BiometricConsentRevision`).
3. **Explicit Provenance & Versioning:** Extracted embeddings are recorded in `enrollment_profiles` with explicit `embedding_namespace` (`sface_128d_v1`, `mobilefacenet_512d_v1`, `kucet_frs_sface_finetuned_v2`) and recognizer SHA-256 provenance.
4. **Staged Approval Pipeline:** Student submissions are staged in `enrollment_submissions` (`PENDING_REVIEW`) and must be approved by an authorized `ADMIN` / `SUPER_ADMIN` / `FACULTY` user before promotion to `enrollment_profiles`.
5. **Protected Object Storage & Deletion Governance:** Sanitized portraits are stored in Cloudinary (`IMAGE_STORAGE_PROVIDER=cloudinary`, `k2_frs/enrollments/portrait_<uuid>`) or local disk (`STORAGE_DIR/k2_frs_enrollments/portrait_<uuid>.jpg` when `local`), with authenticated admin streaming and durable `BiometricDeletionRecord` cleanup queues.

---

## 2. End-to-End Enrollment Lifecycles

### A. Student Portal Staged Enrollment (`/enroll` / `/enrollment`)
1. Authenticated student (`UserRole.STUDENT`) signs in on `/student/login`, reviews DPDP policy (`DPDP_ACT_2023_V1`), and submits portrait via `POST /api/v1/enrollment/submit`.
2. Control plane (`enrollment_service.py`) validates linked student identity, strips EXIF metadata, checks MIME & image bounds (`MAX_UPLOAD_SIZE_MB`, `MAX_IMAGE_WIDTH`/`HEIGHT`), verifies single frontal face detection via YuNet (`DetectorAdapter`), computes `photo_sha256`, stores the portrait via `StorageService`, and creates an `enrollment_submissions` record (`status='PENDING_REVIEW'`) plus a `biometric_consent_revisions` record.
3. Administrators review queued items at `/admin/enrollment`, streaming the portrait through `GET /api/v1/enrollment/submissions/{id}/photo` (authenticated `Cache-Control: private`):
   - `POST /submissions/{id}/reject` -> updates status to `REJECTED` with `rejection_reason` and logs an `AuditEvent`.
   - `POST /submissions/{id}/recapture` -> flags `RECAPTURE_REQUIRED` with retake guidance.
   - `POST /submissions/{id}/approve` -> extracts L2-normalized 128-D SFace (and configured fine-tuned/ArcFace) templates, upserts into `enrollment_profiles`, marks submission `APPROVED`, and logs an `AuditEvent`.

### B. Administrative Direct Enrollment & Departmental Batch Tools
- **Mobile Direct Enroll (`POST /api/v1/enrollment/mobile/direct-enroll`):** Authenticated faculty/admin upload creates/updates a student profile, uploads portrait via `StorageService`, and extracts multi-model embeddings (`mobilefacenet_512d_v1` 512-D, `sface_128d_v1` 128-D, and fine-tuned SFace when enabled) into `enrollment_profiles`.
- **Standalone Offline SQLCipher Enrollment (Teacher Mobile):** Teachers can also enroll portraits and apply reference recorrections directly into encrypted SQLCipher (`LocalDatabaseService` schema v10) for 100% offline dual-fusion inference.

---

## 3. Database Schema (`enrollment_submissions` & `enrollment_profiles`)

Managed in `backend/app/domain/models/student.py` via Alembic migrations (`4b51cc1e9e8f`..`k2v9_report_audit`):

### `enrollment_submissions` Key Columns
| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | UUID (PK) | Unique submission identifier |
| `roll_number` | VARCHAR | Unique institutional student roll number index |
| `full_name` | VARCHAR | Student full legal name |
| `institutional_email` | VARCHAR | Institutional email address |
| `department_code` | VARCHAR | Department identifier |
| `academic_year` | INTEGER | Cohort academic year (1–4) |
| `cohort_id` | UUID (FK, nullable) | Linked `cohorts.id` |
| `photo_storage_path` | VARCHAR | Cloudinary HTTPS URL or local storage key |
| `photo_sha256` / `photo_mime` | VARCHAR | Portrait integrity digest & sanitized MIME type |
| `consent_revision` / `consent_acknowledged` | VARCHAR / BOOLEAN | Accepted policy revision (`DPDP_ACT_2023_V1`) & boolean acknowledgement |
| `status` | Enum | `PENDING_REVIEW`, `APPROVED`, `REJECTED`, `RECAPTURE_REQUIRED`, `WITHDRAWN` |
| `rejection_reason` / `reviewed_by_user_id` / `reviewed_at` | TEXT / UUID / TIMESTAMPTZ | Review decision & reviewer audit metadata |
| `created_at` | TIMESTAMPTZ | Submission timestamp |

Consent transitions are appended to immutable `biometric_consent_revisions`, and extracted embeddings live in `enrollment_profiles` (`vector_data`, `embedding_namespace`, `recognizer_sha256`, `is_active`).

---

## 4. Similarity Matching & Consent Withdrawal

During attendance matching:
- Backend SFace worker defaults (`PolicyVersion`): cosine match threshold `0.363`, separation margin `0.10`, minimum face size `32px`.
- Mobile `OnDeviceVisionService` defaults: `0.380–0.425` cosine threshold depending on active model (`fusion_dual` / `option_1` / `option_3`), `0.080–0.10` separation margin.
- **Consent Withdrawal / Deletion:** Withdrawing consent records a `BiometricConsentRevision`, clears active `EnrollmentProfile.vector_data = []`, and queues `BiometricDeletionRecord` rows for verified portrait and template erasure.
