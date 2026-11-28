# 10 — Frontend Web & Mobile Application Audit

---

## 1. Admin Console (`apps/admin_console/`, Next.js 15 / React 19 / TypeScript)

### 1.1 Critical Defects (P0 / P1)
1. **Hardcoded Root Login & One-Click Tier-1 Auth (`app/login/page.tsx:18-38, 102-125`) — P0**:
   - Exposes hardcoded root credentials and a green button allowing anyone to sign in with unrestricted campus-wide permissions.
2. **Auto-Root-Login & `|| true` Bypass (`app/students/page.tsx:84-109`) — P0**:
   - Automatically invokes `login("koushikkatkam@gmail.com", ...)` on mount and hardcodes `isDeveloper = ... || true`, granting destructive student modification/deletion UI controls unconditionally.
3. **Unauthenticated Direct DB Fallback Route (`app/api/fallback/route.ts` & `lib/supabaseFallback.ts`) — P0**:
   - Exposes `/api/fallback?endpoint=...` with zero authentication and no `NODE_ENV` guard; `supabaseFallback.ts` emits hardcoded `0` frame counts and fake `POSTGRES_CONNECTED` / `detector_approved: true` readiness strings.
4. **Hardcoded Pilot Readiness Badge (`app/pilot/page.tsx:98`) — P1**:
   - Displays static `"Gate G7 Status: READY FOR SIGN-OFF"` instead of computing status dynamically from live backend checks.
5. **JWT Stored in Browser Web Storage (`lib/session.ts:12, 18`) — P1**:
   - Stores bearer tokens in `localStorage`/`sessionStorage`, vulnerable to XSS exfiltration.
6. **Development Defaults & Proxy Headers (`lib/api.ts:10-16, 119`) — P1**:
   - Defaults `NEXT_PUBLIC_API_URL` to `http://localhost:8000/api/v1` and attaches `"ngrok-skip-browser-warning": "1"` on every request.
7. **Monolithic UI Files (`app/demo/page.tsx` 1,067 lines, `app/students/page.tsx` 949 lines, `app/enroll/page.tsx` 928 lines, `lib/api.ts` 1,309 lines) — P2**:
   - Tightly couples layout, API mutations, and table logic; lacks isolated feature hooks/components.

### 1.2 Page-by-Page Functional Status
| Route | Backend Backing | Issues Observed |
| :--- | :--- | :--- |
| `/` (Executive Dashboard) | `/enrollment/dashboard/stats` | Clean live integration in prod; falls back cleanly to error/empty state since `api.ts` disables fallback in prod. |
| `/login`, `/student/login` | `/auth/login` | `/login` has P0 hardcoded root credentials; `/student/login` is clean. |
| `/students` | `/academic/students`, `/demo/enrolled-students` | P0 auto-root-login + `|| true` bypass; remove demo dependency for portraits. |
| `/admin`, `/admin/appeals`, `/admin/enrollment` | `/enrollment/submissions`, `/attendance/appeals` | Backed by real FastAPI endpoints; needs loading/error boundaries audit. |
| `/academic/structure`, `/offerings`, `/joint-groups` | `/academic/*` | Backed by real CRUD endpoints. |
| `/pilot` | `/enrollment/dashboard/stats`, `/governance/status` | Hardcoded `"READY FOR SIGN-OFF"` badge must become data-driven. |
| `/demo` | `/demo/analyze`, `/demo/enrolled-students` | Dev/Demo tool; returns 404 in production when `DEMO_ENABLED=False`—UI route `/demo` should also be gated or hidden in production nav. |
| `/enroll` | `/enrollment/submit` | Works for public intake; requires server-side abuse/CAPTCHA protection before public exposure. |
| `/reports/attendance`, `/system/readiness`, `/audit/logs`, `/governance`, `/student` | Real `/api/v1/*` endpoints | Functional; `/system/readiness` depends on backend fixing `health.py` worker probe. |

---

## 2. Teacher Mobile App (`apps/teacher_mobile/`, Flutter 3.47 / Dart 3.13)

### 2.1 Critical & High-Priority Defects
1. **SQLCipher Encryption Key Omitted (`core/database/local_database_service.dart:34`) — P0**:
   - Imports `sqflite_sqlcipher`, yet calls `openDatabase(path, version: 3, ...)` with **no `password:` argument**. Student profiles, portraits, and embeddings on the Android device are stored in **plaintext SQLite**, contradicting documented AES-256 claims.
2. **Offline Session ID Creation Without Server Verification (`logic/session_provider.dart:80-108`) — P1**:
   - `selectOffering` creates a local `SES-...` UUID and advances state to `SessionState.rosterFrozen` even if `_api.createSession()` fails, allowing frames to be captured against a non-existent server session ID.
3. **Simulated Model Downloader (`core/ai/model_pack_manager.dart:73-85`) — P2**:
   - `installPack` executes a fake `Future.delayed(150ms)` progress bar without downloading model weights or verifying SHA-256 digests.
4. **Hardcoded Faculty Directory PII & Login Quick-Fill (`data/kucet_faculty_directory.dart`, `presentation/screens/login_screen.dart:28, 516`) — P1**:
   - Bundles 20+ real faculty Gmail emails inside APK assets/code and offers a one-tap quick-fill login shortcut.
5. **UI Thread ONNX Inference (`core/ai/on_device_vision_service.dart`) — P2**:
   - Newly wired real `onnxruntime` inference + 5-point affine warp solves the `0 Granted` raw-pixel bug, **but executes synchronously on the main Dart isolate**, risking frame drops during 15+ face classroom sweeps. Needs offloading via `Isolate.run` / worker isolate.
6. **Diverged Contract File (`data/models/domain_contracts.dart` vs `packages/contracts/lib/domain_contracts.dart`) — P1**:
   - SHA-256 differs (`486c027dc83e` vs `990e151a033c`), risking wire enum drift.
7. **Default Localhost Endpoint & Unconditional `ngrok` Header (`core/network/api_service.dart:19, 74`) — P1**:
   - While `kReleaseMode` rightly blocks `http://` and `127.0.0.1` at runtime (`_validateBaseUrl`), release APK builds require explicitly passing `--dart-define=API_URL=https://...`, and every request still attaches `ngrok-skip-browser-warning`.

### 2.2 Positive Mobile Engineering Controls
- **Encrypted Offline Commit Journal (`core/network/offline_sync_journal.dart`)**: Verified encryption at rest, tamper detection, and persistence across app restarts without minting fake attendance receipts.
- **No Silent Absent Defaults**: Verified via Riverpod state-machine tests (`session_provider_test.dart`): missing faculty adjudication rejects commit.
- **Real On-Device Neural Inference**: All 3 models (`mobilefacenet_w600k.onnx`, `face_recognition_sface_2021dec.onnx`, `kucet_frs_sface_finetuned.onnx`) are now wired with mathematical parity.
