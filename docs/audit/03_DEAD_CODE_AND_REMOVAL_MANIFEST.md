# 03 — Dead Code, Duplication, and Removal Manifest

This audit identifies unused source files, duplicate model binaries, drifted duplicated contracts, redundant scripts, and dead routes across the repository, backed by static cross-reference inspection.

---

## 1. Evidence-Backed Removal & Consolidation Manifest

| File / Component | Why Unnecessary / Duplicate | Reference Evidence | Impact of Removal | Replacement Required | Risk | Recommended Action |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `models/face_detection_yunet_2023mar.onnx` & `models/face_recognition_sface_2021dec.onnx` | Byte-for-byte SHA-256 duplicates (`8f2383e4dd3c` & `0ba9fbfa01b5`) of files already in `backend/models/` | SHA-256 verification; `backend/models/` is the canonical path in `docker-compose.prod.yml` & `scripts/download_vision_models.py` | Saves ~37 MB local disk clutter; prevents editing wrong model folder | Use `backend/models/` exclusively | None | **REMOVE** (`models/` directory) |
| `tmp_hf/kucet_frs_sface_finetuned.onnx` | 0.09 MB incomplete/temporary ONNX artifact | Zero code references anywhere in repo | None | `backend/models/kucet_frs_sface_finetuned.onnx` (42.88 MB) | None | **REMOVE** |
| `backend/app/migrations/enable_supabase_rls.py` (46 LOC) | One-off Supabase RLS patch script; superseded by Alembic migrations `7e84ff4f9c9c`, `8f95aa1b2c3d`, `a1b2c3d4e5f6` | Zero imports across `backend/app`, `backend/tests`, `scripts`, or `.github` | None; removes confusion between `app/migrations/` and `alembic/` | Alembic `backend/alembic/versions/` | None | **REMOVE** |
| `backend/app/migrations/fix_supabase_linter_issues.py` (47 LOC) | One-off SQL linter script unreferenced by runtime | Zero external references | None | Alembic migrations | None | **REMOVE** |
| `backend/app/migrations/resolve_supabase_linter_issues.py` (126 LOC) | Duplicate/expanded one-off Supabase linter script | Zero external references | None | Alembic migrations | None | **REMOVE** |
| `backend/app/migrations/purge_mock_data.py` (65 LOC) | Legacy cleanup script unreferenced by app or tests | Zero external references | None | Archive or move to `scripts/` if needed | None | **REMOVE** |
| `apps/admin_console/app/api/fallback/route.ts` (23 LOC) | Unauthenticated Next.js fallback route exposing Supabase tables | Only called by `apps/admin_console/lib/api.ts` inside `NODE_ENV === "development"` | Eliminates P0 unauthenticated API bypass | Real backend API `/api/v1/*` | Low (dev only) | **REMOVE** |
| `apps/admin_console/lib/supabaseFallback.ts` (307 LOC) | Duplicates backend query aggregation client-side with hardcoded `0`/status values | Only imported by `api.ts` (in dev) and `api/fallback/route.ts` | Eliminates split-brain querying and fake telemetry | Run local/staging FastAPI backend directly | Low | **REMOVE** |
| `apps/teacher_mobile/lib/data/kucet_faculty_directory.dart` (~260 LOC) | Static directory exposing 20+ faculty Gmail addresses inside mobile APK | Referenced only by demo login selector | Eliminates PII exposure inside binary | Fetch authorized user profile post-login | Low | **REMOVE** |
| `apps/teacher_mobile/lib/data/models/domain_contracts.dart` (~965 LOC) vs `packages/contracts/lib/domain_contracts.dart` (965 LOC) | Drifted duplicate Dart contract file (`486c027dc83e` vs `990e151a033c`) | SHA-256 mismatch | Eliminates serialization drift between packages and mobile app | Symlink/codegen or single canonical generator script copying `packages/contracts` -> `apps/teacher_mobile` | Medium | **CONSOLIDATE** |
| `apps/admin_console/app/admin/login/page.tsx` (7 LOC) & `app/enrollment/page.tsx` (5 LOC) | Thin redirect/wrapper pages duplicating `/login` and `/enroll` | Check route links across sidebar | Verify internal links first, keep Next.js redirect only if external bookmarks rely on them | `/login` & `/enroll` | Low | **ARCHIVE / CONSOLIDATE** |
| `backend/verify_backend.py` (256 LOC) & `apps/teacher_mobile/lib/core/config/supabase_config.dart` (5 LOC) | `supabase_config.dart` only used by dead `anon`-blocked `_fetchFromSupabase`; `verify_backend.py` is CI verification script | `verify_backend.py` called by `ci.yml:123, 359`; `supabase_config.dart` used in `class_pack_manager.dart` | Keep `verify_backend.py` (CI dependency); remove direct REST `SupabaseConfig` in mobile once packs download from backend API | Authenticated backend `/api/v1/packs` | Medium | **KEEP `verify_backend.py`; REFACTOR `supabase_config.dart`** |

---

## 2. Duplicate Implementations Identified

1. **Dual Contract Sources of Truth**:
   - `packages/contracts/src/domain_contracts.ts` (TypeScript)
   - `packages/contracts/lib/domain_contracts.dart` (Dart)
   - `apps/teacher_mobile/lib/data/models/domain_contracts.dart` (Diverged copy)
   - `apps/admin_console/lib/api.ts` (Defines custom interfaces like `StudentListItem`, `GovernanceSummary` independently of `packages/contracts/src/domain_contracts.ts`)
2. **Duplicate Model Inference Pipelines**:
   - `backend/app/worker/adapters/recognizer_adapter.py` (uses BOTH `onnxruntime` AND `cv2.FaceRecognizerSF`)
   - `backend/app/worker/adapters/arcface_adapter.py` (uses `onnxruntime` directly)
   - `backend/app/services/demo_service.py` (re-implements detection/matching/gallery loading loop separately from `worker/worker.py`)
   - `backend/app/services/enrollment_service.py` (re-implements quality/embedding extraction logic alongside `demo_service.py`)
3. **Duplicate On-Device & Cloud Fallback Query Logic**:
   - `apps/admin_console/lib/supabaseFallback.ts` duplicates SQL joins and aggregations already implemented in `backend/app/services/analytics_service.py`, `academic_service.py`, and `enrollment_service.py`.
4. **Duplicate Supabase Linter Scripts**:
   - `backend/app/migrations/fix_supabase_linter_issues.py` (47 LOC) and `resolve_supabase_linter_issues.py` (126 LOC).

---

## 3. Applied Alembic Migrations (DO NOT DELETE)

The following 9 migrations under `backend/alembic/versions/` form the live schema chain (current Supabase head `a1b2c3d4e5f6`) and **MUST BE RETAINED**:
1. `3a42e90c6daf_initial_v7_1_baseline.py`
2. `4b51cc1e9e8f_add_enrollment_submissions.py`
3. `5c62dd2f0b7a_add_users_dept_firebase_uid_token_ver.py`
4. `6d73ee3e8b8b_add_student_lifecycle_and_data_corrections.py`
5. `7e84ff4f9c9c_enable_rls_and_fk_indexes.py`
6. `8f95aa1b2c3d_tighten_supabase_rls_and_add_user_student_id.py`
7. `9a06bb2c4d3e_add_outbox_events.py`
8. `a1b2c3d4e5f6_enable_rls_outbox_and_benchmarks.py`

---

## 4. Measured Removable Volume Estimate

- **Safely Removable Code Files**: 9 source files (`backend/app/migrations/*.py`, `apps/admin_console/app/api/fallback/route.ts`, `lib/supabaseFallback.ts`, `kucet_faculty_directory.dart`) + `models/` duplicate binaries + `tmp_hf/`.
- **Estimated Safely Removable Code LOC**: **~874 LOC** (284 Python LOC + 330 TS LOC + ~260 Dart LOC), plus **~1,900+ LOC** if `demo_service.py` and `/demo` pages are moved/stripped from production builds, plus **~37.2 MB** of duplicate binary files.
- **Estimated Consolidation Savings**: Unifying `domain_contracts.dart` + TypeScript interfaces in `api.ts` eliminates ~1,200 LOC of drifted type boilerplate.
