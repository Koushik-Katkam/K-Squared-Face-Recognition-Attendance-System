# Website Architecture: Student Enrollment Portal & Admin Console
**K² FRS Architecture Documentation**  
*Status: IMPLEMENTED & VERIFIED*

---

## 1. Overview & Routing Architecture

The Next.js 16.5 web application (`apps/admin_console`) provides institutional administration dashboards, student self-service & consent portals, enrollment review workflows, attendance reports, and pilot/demo tooling backed by an `HttpOnly` cookie BFF proxy (`/control-plane/[...segments]/route.ts`).

### Primary Route Catalog (24 App Router `page.tsx` Routes)

| Route | Access Level | Description |
| :--- | :--- | :--- |
| `/` | Authenticated (`ADMIN` / `SUPER_ADMIN` / `SUB_ADMIN` / `FACULTY`) | Executive KPI dashboard (unauthenticated visitors redirect cleanly to `/enroll`) |
| `/enroll`, `/enrollment` | Protected (`STUDENT` auth / Portal entry) | Mobile-first student biometric portal (`GET /student/me`, camera/file upload, `DPDP_ACT_2023_V1` consent) |
| `/student`, `/student/login` | Public / `STUDENT` | Student portal home, attendance view, appeals, and student sign-in |
| `/login`, `/login/account-code`, `/admin/login` | Public | Role-aware authentication, one-time account setup/recovery codes, MFA challenge support |
| `/admin` | Protected (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`) | Institutional administration landing view |
| `/admin/enrollment` | Protected (`SUPER_ADMIN`, `ADMIN`) | Biometric enrollment verification queue (`PENDING_REVIEW`, `APPROVED`, `RECAPTURE_REQUIRED`, `REJECTED`) |
| `/admin/appeals` | Protected (`SUPER_ADMIN`, `ADMIN`, `FACULTY`) | Student attendance appeals adjudication workflow |
| `/students` | Protected (`SUPER_ADMIN`, `ADMIN`) | Database-backed institutional student registry, lifecycle controls & CSV import |
| `/academic/structure` | Protected (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`) | Departments, cohorts, academic years, terms, and subjects |
| `/academic/offerings` | Protected (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`) | Course offerings, enrollments & faculty assignments |
| `/academic/timetable` | Protected (`SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`) | Timetable slots, faculty substitutions & exceptions |
| `/academic/joint-groups` | Protected (`SUPER_ADMIN`, `ADMIN`) | Authorized mixed/joint-class cohorts |
| `/roster-preview` | Protected (`ADMIN`, `FACULTY`) | Live roster freeze & DPDP consent inspector |
| `/reports/attendance` | Protected (`SUPER_ADMIN`, `ADMIN`, `FACULTY`) | Official per-conducted-unit attendance analytics & CSV/XLSX exports |
| `/governance` | Protected (`SUPER_ADMIN`, `ADMIN`) | DPDP consent telemetry, ephemeral storage purge & `BiometricDeletionRecord` queue |
| `/audit/logs` | Protected (`SUPER_ADMIN`, `ADMIN`) | Institutional audit trail browser (biometrics strictly redacted) |
| `/system/readiness` | Protected (`SUPER_ADMIN`, `ADMIN`) | Runtime health, DB pool saturation, model registry approvals & DLQ inspection |
| `/pilot`, `/demo` | Protected / Dev-gated | Pilot monitoring view and gated multi-model visualizer |
| `/account` | Authenticated | Password update, TOTP MFA enrollment/recovery codes & active session revocation |

---

## 2. Student Biometric Onboarding (`/enroll` & `/student`)

- Pre-populates authenticated student identity (`roll_number`, `full_name`, `institutional_email`, `department_code`, `academic_year`) from `GET /student/me`.
- Captures portrait via HTML5 `MediaDevices.getUserMedia()` (`facingMode: "user"`) or JPEG/PNG upload, displays preview, requires explicit checkbox acceptance of **`DPDP_ACT_2023_V1`** consent policy, and submits `FormData` to `POST /api/v1/enrollment/submit`.
- Tracks statuses: `PENDING_REVIEW`, `APPROVED`, `RECAPTURE_REQUIRED`, `REJECTED`, and `WITHDRAWN`.

---

## 3. Authentication & Cookie-Backed BFF (`/control-plane/[...segments]`)

- Browser requests never store raw bearer JWT tokens in `localStorage`.
- Sign-in posts credentials through the Next.js server handler (`app/control-plane/[...segments]/route.ts`), which stores the JWT inside an **`HttpOnly`, `SameSite=Lax` cookie (`frs_web_session`)** and attaches `Authorization: Bearer ...` server-side when forwarding to the FastAPI backend.
- `apps/admin_console/lib/session.ts` persists only non-secret user display metadata (`kucet_frs_auth_user`), purges any legacy token keys, and broadcasts cross-component sign-out via `window.dispatchEvent(new Event("frs:admin:logout"))`.

---

## 4. Biometric Verification Queue (`/admin/enrollment`) & Directory (`/students`)

- Filter tabs track `PENDING_REVIEW`, `APPROVED`, `RECAPTURE_REQUIRED`, and `REJECTED` submissions.
- Photos stream securely through the BFF via `GET /api/v1/enrollment/submissions/{id}/photo` (`Cache-Control: private`).
- **Approve** (`POST /submissions/{id}/approve`) runs **YuNet (`DetectorAdapter`)** + SFace 128-D extraction and stores templates in **`enrollment_profiles`**.
- **Student Directory (`/students`)** is restricted in `sidebar.tsx` to `SUPER_ADMIN` and `ADMIN`, querying live `GET /api/v1/academic/students` records.
