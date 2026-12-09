# 16 — Production Acceptance & Release Checklist

Every item below must pass **against live production infrastructure** before declaring K² FRS open for institutional attendance.

---

## 1. Pre-Release Security & Hygiene Gates
- [x] `apps/admin_console/app/login/page.tsx` contains zero hardcoded credentials and zero one-click root login buttons *(verified in codebase & CI)*.
- [x] `apps/admin_console/app/students/page.tsx` has zero auto-login calls and zero `|| true` authorization short-circuits *(verified in codebase & Playwright E2E)*.
- [x] `apps/admin_console/app/api/fallback/route.ts` and `lib/supabaseFallback.ts` are removed *(deleted on `main`)*.
- [x] `backend/app/services/academic_service.py` enforces role/department RBAC without hardcoded personal emails *(verified in `main`)*.
- [ ] All seeded accounts have rotated high-entropy production passwords in live institutional PostgreSQL / Supabase (`CRED-ROTATION` custodian action).
- [x] Mobile SQLite database (`local_database_service.dart`, schema v10) retrieves key from `flutter_secure_storage` / Android Keystore and opens `sqflite_sqlcipher` fail-closed.
- [x] `Image.MAX_IMAGE_PIXELS` is bounded (`40_000_000`) and upload handlers use chunked bounded readers (`ingress_service.py`, `academic.py`).
- [x] Rate limiter & Uvicorn proxy headers (`--proxy-headers --forwarded-allow-ips`) restrict forwarded IP parsing to trusted proxy boundaries.
- [ ] Release Android APK built with permanent institutional upload keystore, `CLASS_PACK_PUBLIC_KEY_B64`, and `EXPECTED_SIGNER_SHA256` verification in CI (`deploy.yml`).
- [ ] `ENVIRONMENT=production` live host check: `/api/v1/demo/*` returns `404`, CORS blocks unauthorized origins, `SECRET_KEY` and `RECEIPT_SIGNING_KEY` configured with >= 32 random bytes.

## 2. Infrastructure & Runtime Gates
- [ ] Permanent cloud/campus VPS running `docker-compose.prod.yml` with TLS 1.3 via Caddy (`https://api.frs.kucet.ac.in` / `APP_DOMAIN`).
- [x] Containerized ONNX models (`face_detection_yunet_2023mar.onnx`, `face_recognition_sface_2021dec.onnx`, etc.) baked into `/app/models` in `backend/Dockerfile` & `Dockerfile.worker` *(verified in local Docker smoke build; re-verify on target prod host)*.
- [ ] Live production `/api/v1/health/readiness` returns `200 READY` checking active `worker_heartbeats` timestamp and `ModelArtifact` rows.
- [x] SSE `/api/v1/events/stream` detaches PostgreSQL session prior to streaming and delivers cross-container events via `outbox_events` relay *(verified in code & PG16 tests; re-verify on target prod host)*.
- [ ] Recurring daily encrypted PostgreSQL backup job configured and tested via `scripts/database_backup_restore.py` restore drill on live host.

## 3. End-to-End Zero-Laptop Physical Verification (18-Step Sign-Off)
1. [ ] Developer laptop is **completely powered off**.
2. [ ] Open signed production Android APK on physical device (`RMX5003`).
3. [ ] Connect solely via cellular mobile data or institutional Wi-Fi.
4. [ ] Authenticate real faculty user via HTTPS `/api/v1/auth/login` or `/auth/firebase`.
5. [ ] Retrieve real faculty subject assignments (`/academic/offerings`).
6. [ ] Select class & freeze immutable classroom roster snapshot (`/sessions`).
7. [ ] Capture 2–3 multi-angle classroom sweep photographs.
8. [ ] Upload actual JPEG bytes securely (`POST /sessions/{id}/batches/{id}/frames`).
9. [ ] Verify `vision-worker` container detects & extracts SFace embeddings on server.
10. [ ] Receive real candidate proposals via API/SSE (`/sessions/{id}/proposal`).
11. [ ] Verify unknown faces route to `UNKNOWN`, lookalikes to `REVIEW`, blur/small to `INSUFFICIENT_EVIDENCE` (never automatic `ABSENT`).
12. [ ] Execute faculty human review & toggle manual decisions (including non-biometric consent-withheld students).
13. [ ] Submit attendance commit (`/sessions/{id}/commit`).
14. [ ] Verify atomic persistence in PostgreSQL (`attendance_records`, `audit_events`).
15. [ ] Receive server-signed HMAC-SHA256 `CommitReceipt` (`RECEIPT_SIGNING_KEY`).
16. [ ] Open Admin Console (`https://frs.kucet.ac.in`) and verify updated session counts & student percentages.
17. [ ] Retrieve receipt and student portal records from a second authorized device.
18. [ ] Restart `backend-api`, `vision-worker`, and client app; confirm full persistence and idempotent receipt verification (`/receipt/verify`).
