# 16 — Production Acceptance & Release Checklist

Every item below must pass **against live production infrastructure** before declaring K² FRS open for institutional attendance.

---

## 1. Pre-Release Security & Hygiene Gates
- [ ] `apps/admin_console/app/login/page.tsx` contains zero hardcoded credentials and zero one-click root login buttons.
- [ ] `apps/admin_console/app/students/page.tsx` has zero auto-login calls and zero `|| true` authorization short-circuits.
- [ ] `apps/admin_console/app/api/fallback/route.ts` and `lib/supabaseFallback.ts` are removed.
- [ ] `backend/app/services/academic_service.py` enforces role/department RBAC without hardcoded personal emails.
- [ ] All seeded accounts have rotated high-entropy production passwords in PostgreSQL.
- [ ] Mobile SQLite database (`local_database_service.dart`) passes key retrieved from `flutter_secure_storage` into `sqflite_sqlcipher` `openDatabase(password: ...)`.
- [ ] `Image.MAX_IMAGE_PIXELS` is bounded (e.g. 40 MP) and upload handlers bound streaming bytes.
- [ ] Rate limiter parses trusted `X-Forwarded-For` from Caddy internal subnet only.
- [ ] Release Android APK is signed with the permanent institutional upload keystore (zero throwaway CI keys).
- [ ] `ENVIRONMENT=production` verified: `/api/v1/demo/*` returns `404`, CORS blocks unauthorized origins, `SECRET_KEY` is >=32 random bytes.

## 2. Infrastructure & Runtime Gates
- [ ] Permanent cloud VPS running `docker-compose.prod.yml` with TLS 1.3 via Caddy (`https://api.frs.kucet.ac.in`).
- [ ] Containerized ONNX models verified inside running `backend-api` & `vision-worker` containers without host-directory masking failures.
- [ ] `/api/v1/health/readiness` returns `200 READY` checking real `worker_heartbeats` timestamp (`<30s` old) and `ModelArtifact` rows; stopping worker causes `/readiness` to report worker degraded (`503` / `DEGRADED`).
- [ ] SSE `/api/v1/events/stream` detaches PostgreSQL session before streaming and delivers cross-container worker events via outbox relay.
- [ ] Daily encrypted PostgreSQL backup job configured and tested via full restore verification.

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
15. [ ] Receive server-signed HMAC-SHA256 `CommitReceipt`.
16. [ ] Open Admin Console (`https://frs.kucet.ac.in`) and verify updated session counts & student percentages.
17. [ ] Retrieve receipt and student portal records from a second authorized device.
18. [ ] Restart `backend-api`, `vision-worker`, and client app; confirm full persistence and idempotent receipt verification (`/receipt/verify`).
