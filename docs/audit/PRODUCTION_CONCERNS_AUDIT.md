# Production-Concerns Audit — Verification Matrix

Date: 2026-12-12 · Branch: `feat/encrypted-sync-and-mobile-ux` (PR #55) · Method: code-level
inspection of backend, admin console, mobile, Compose/Caddy, and GitHub workflows.
Statuses: **Implemented** · **Partial** (exists with a known limit, stated) ·
**Missing** · **N/A by design** (correctly absent for this single-campus topology).

Topologies that matter: one PostgreSQL primary is the system of record (CP), the
vision queue is a Postgres lease table, and deploys are single-host Docker Compose
behind Caddy. Items like Kubernetes/sharding/multi-region are therefore marked
N/A-by-design rather than "TODO" — adopting them without a second site or replica
set would add cost and failure modes without adding availability.

## 1. Traffic shaping & resilience

| Concern | Status | Evidence / limit |
|---|---|---|
| Rate Limiting | Partial | Sliding-window limiter `backend/app/core/rate_limiter.py`, wired in `main.py`; `Retry-After` on 429. Limit state is per-process (single uvicorn worker today) — move to Redis/Postgres before running >1 API replica. `/auth/google` added to the strict IP limiter in this change; `/metrics` removed from the exemption (it runs DB counts). |
| Caching | Partial | API JSON now defaults to `Cache-Control: private, no-store` (outermost security middleware in `main.py`); BFF forces `no-store`. No ETag/304 or shared cache — deliberate for authenticated biometric-adjacent JSON. |
| Load Balancing | Missing | Caddy proxies to a single `backend-api:8000` upstream (`infra/Caddyfile`). Add upstream pool + `lb_policy` only when a second replica exists. |
| Reverse Proxies | Implemented | Caddy TLS termination, body cap, SSE `flush_interval -1`, forwarded headers (`infra/Caddyfile`). |
| API Gateways | Partial | Next.js BFF `/control-plane/[...segments]` (same-origin CSRF check, HttpOnly cookie). Now has a 15 s upstream timeout (SSE exempt) and forwards `Idempotency-Key`/`If-None-Match`. Mobile calls the API directly with Bearer tokens. |
| Circuit Breakers | Partial | `backend/app/core/circuit_breaker.py` guards Cloudinary upload/delete; HALF_OPEN now admits a single probe. Clerk/Google verification calls are not yet breaker-wrapped. |
| Timeouts | Partial | DB pool/connect/statement timeouts (`config.py`, `database.py`), Clerk 10 s, remote-image 15 s, BFF 15 s (this change). |
| Retries | Partial | Queue lease retries with backoff; mobile journal replay (see Exponential Backoff). No generic server retry helper for outbound HTTP. |
| Exponential Backoff | Partial | Queue retry now `min(60s, 2^attempt)` **+ 0–20 % jitter** (`queue_service.retry_backoff_seconds`); mobile journal jittered; admin SSE capped jittered retry (this change). |
| Idempotency | Implemented | Commit idempotency key + payload-conflict check, frame/job/session keys, sync `op_id` dedupe. |
| Message Queues | Implemented | Postgres lease queue: `SKIP LOCKED` claim, lease token fencing, heartbeat CAS (`queue_service.py`). |
| Pub/Sub | Partial | Transactional outbox relay → in-memory subscriber queues (bounded 200, drop-slow). No external broker. |
| Event-Driven Architecture | Partial | Outbox events dispatched by a 1 s relay loop; SSE delivery DB-polls (see SSE row). |
| Distributed Transactions | N/A by design | Single-DB ACID commits with advisory locks; no 2PC/XA and none needed with one primary. |
| Saga Pattern | N/A by design | Multi-step flows are intra-transaction; outbox publish happens inside the job transaction. Compensating deletes exist for orphaned uploads. |
| Dead Letter Queues | Implemented | Exhausted leases → `TERMINAL_FAILURE`, staff-only DLQ list + manual requeue (`health.py` `/queue/dead-letter`). Manual requeue resets attempts (operator decision). |
| Cron Jobs | Partial | In-process sweeps (retention hourly, biometric deletions 60 s, outbox relay 1 s), GH weekly security cron, mobile background sync. Sweeps lack leader election (see Leader Election). |
| WebSockets | Missing | SSE is the chosen push transport; no WS endpoint. |
| Long Polling | Partial | Client-side short polling only (proposal poll 12×800 ms; worker queue poll 2 s). No server-held long-poll. |
| Server-Sent Events | Partial | Ticket-authenticated, channel-scoped, re-authenticated per poll (`api/v1/events.py`). Known scaling limit: each connection DB-polls every 1 s against a 20+10 pool; drive it from broadcaster queues before >~50 concurrent subscribers. |
| Backpressure | Partial | Bounded subscriber queues, DB pool bounds, upload-size guardrails, mobile journal cap 500. Live SSE path bypasses the broadcaster queue today (above). |
| HTTP/2 & HTTP/3 | Partial | Caddy terminates TLS (HTTP/2 at the edge); `443/udp` now published in prod Compose for HTTP/3/QUIC. Uvicorn upstream is HTTP/1.1 inside the private network. |
| gRPC | N/A by design | REST/JSON only; no internal service mesh. |
| Webhooks | Partial | No app webhooks. Deploy webhook now bounded (`--max-time 30 --retry 3`). Inbound webhooks would need HMAC signing + replay window before any are accepted. |
| API Versioning | Partial | Single `/api/v1` mount; no v2/deprecation machinery yet — add when a breaking change is scheduled. |
| Feature Flags | Partial | Env kill-switches (`PHOTO_CAPTURE_ENABLED`, `DEMO_ENABLED`, provider toggles). No flag service, % rollouts, or persisted flags. |

## 2. Data, consistency & concurrency

| Concern | Status | Evidence / limit |
|---|---|---|
| Database Indexing | Implemented (this change) | Migration `k2v9_prod_fk_indexes` adds FK/filter indexes (receipts by session+version, batches by session, evidence by frame, sessions by offering, students by cohort, jobs by frame/session, substitutions by original faculty) and rebuilds the job-claim index to match the claim query. ORM `index=True` declarations aligned (incl. `User.department_id` drift fix). |
| Query Optimization | Partial | `selectinload` + batched `IN` prefetches in worker/review/sync. Analytics still aggregates some sets in Python. |
| N+1 Queries | Partial | Fixed in worker/review/sync paths; known remaining loops in dashboard counters, XLSX export, faculty schedule (batch-fetch fixes documented, not yet applied). |
| Connection Pooling | Implemented | SQLAlchemy pool 20+10, 30 s timeout, recycle/pre-ping, statement timeout. File-SQLite dev now gets WAL + `busy_timeout=30000` (this change). No PgBouncer — add before multi-replica API tier. |
| Read Replicas | Missing | One engine/one `DATABASE_URL`. |
| Sharding | Missing / N/A | Single-campus row volumes do not justify sharding. |
| Partitioning | Missing | Append-only tables (audit/outbox/evidence) are indexed but unpartitioned; revisit at >10⁷ rows. |
| Replication | Missing (DB-level) | Outbox relay is event fan-out, not DB replication. PG HA is host/managed-DB territory. |
| Leader Election | Partial | Outbox relay uses `pg_try_advisory_xact_lock`; job claiming is leaderless. Retention/deletion sweeps run in every worker (deduplicated by claim CAS). |
| CAP Theorem | Partial (implicit CP) | Core is CP (fail-fast without PG, row/advisory locks). Edge is AP (offline mobile sync, LWW). No written CAP decision — recorded here for the first time. |
| Eventual Consistency | Partial | Outbox + LWW sync. **Sync cursor fixed in this change**: pull/status/push cursors are now the max `Student.updated_at` actually returned/touched (ordered by `(updated_at, id)`), never wall-clock `now`, which previously could skip mid-request commits. Push batches capped at 500 ops. Residual: stamp-vs-commit ordering under concurrent writers — a DB sequence/`xmin` cursor is the eventual hardening. |
| Optimistic Locking | Partial | CAS on token rotation, MFA revision, session generation, consent revision. No `version_id_col` on ORM models; sync profile writes are LWW by design. |
| Pessimistic Locking | Implemented | `SELECT … FOR UPDATE` in commit/consent/ingress/review/queue paths. |
| Distributed Locks | Partial | Postgres advisory locks (consent, commit, session-create, term, timetable namespaces — note consent/commit share lock class 16309; separate constants recommended). No Redis/Redlock. |
| Race Conditions | Partial | Lease fencing + CAS on the hot paths. Known: sync blind-overwrite LWW, enrollment-profile duplicate-active race (needs unique constraint + upsert), heartbeat read-modify-write. |
| Deadlocks | Partial | Sorted consent lock acquisition; no deadlock-retry wrapper anywhere. Global lock-ordering doc + bounded retry on `40P01/40001` recommended for commit/publish paths. |
| Memory Leaks | Partial | Bounded broadcaster queues/deques, gallery cache (now lock-guarded), rate-limiter purge. SLO event deque now `maxlen=100_000` (this change). Sync pull still materialises the full bundle in memory. |
| Garbage Collection | N/A | CPython runtime defaults; resource hygiene is via session/engine disposal. |
| Thread Safety | Partial | Limiter/SLO/breaker/crypto guarded. Gallery cache lock added in this change. |
| Database Migrations | Implemented | 34-revision linear Alembic chain, prod/staging never `create_all`; indexes built non-concurrently (acceptable at current row counts; use `CREATE INDEX CONCURRENTLY` for large tables). |
| Schema Versioning | Partial | Alembic + domain versions (receipt/profile/snapshot/token/consent/generation). `AttendanceSession.policy_version_id` is a plain string without FK. |

## 3. Deployment & infrastructure

| Concern | Status | Evidence / limit |
|---|---|---|
| CI/CD | Implemented | 15-job CI (`.github/workflows/ci.yml`), exact-SHA-gated CD (`.github/workflows/deploy.yml`), weekly security audit. Deploy can report success with neither target configured (documented in workflow summary) — split build/deploy jobs before relying on it as a signal. |
| Docker | Partial | Multi-stage non-root images; prod healthchecks on postgres/backend (worker/admin none); prod Compose defaults image tag `latest` and pins `container_name` (blocks replicas). |
| Kubernetes | Missing / N/A | Single-host Compose is the deliberate topology; see header note. |
| Helm Charts | Missing / N/A | Follows Kubernetes. |
| Infrastructure as Code | Partial | Declarative Compose + Caddy + Alembic; host provisioning is manual SSH. |
| Terraform | Missing | No cloud provisioning layer exists. |
| Service Discovery | Partial | Static Compose DNS (`backend-api:8000`). Sufficient for one host. |
| Autoscaling | Missing | Resource limits only; no replicas/HPA. |
| Horizontal Scaling | Missing | Single instance per service (see Load Balancing). Stateless API tier is replica-ready except per-process rate limiter/breaker/SLO state — externalise those first. |
| Vertical Scaling | Partial | Per-service CPU/memory limits + reservations in prod Compose. |
| CDN | Partial | Cloudinary (signed URLs) for images when configured; prod defaults to local disk. No CDN for web/API. |
| Edge Caching | Missing | Caddy sets headers/proxies only; API/BFF are `no-store` by policy. |
| Cache Invalidation | Partial | Cloudinary delete uses `invalidate=True`; no ETag/purge strategy for web/API (consistent with no-store policy). |
| Blue-Green Deployment | Missing | Single upstream pair; one `compose up -d`. |
| Canary Releases | Missing | No traffic-percentage or analysis stage. |
| Rolling Deployments | Partial | Compose recreates in dependency order; no connection draining. |
| Rollbacks | Partial | SHA-tagged images retained in GHCR; rollback is manual (re-tag/re-deploy previous SHA). No automated revert/smoke gate — recommended next CD step. |
| Health Checks | Partial | Postgres + backend in prod Compose; worker/admin lack healthchecks. |
| Liveness & Readiness Probes | Implemented | Separate `/health/liveness` (process) and `/health/readiness` (DB + model hashes + registry + worker heartbeat + storage, fail-closed 503). |
| Build Caching | Implemented (this change) | `cache-from/to: type=gha` on all three Docker builds; pip/npm/Flutter caches already in CI. |
| Dependency Hell | Implemented | Hash-pinned lockfiles (`--require-hashes`), pip-audit/npm-audit gates, Dependabot, weekly security workflow. |
| Cold Starts | N/A | Long-running containers; ONNX models baked into images. |
| Serverless Limits | N/A | No serverless functions. |
| Cost Optimization | Partial | Resource limits/reservations; no rightsizing or cost alerting. |
| Multi-Region Deployment | Missing / N/A | One host, one campus. |
| Chaos Engineering | Partial | Lease reap, DLQ, circuit breaker, PG stress CI act as implicit fault tests; no scheduled chaos experiments. |

## 4. Observability & operations

| Concern | Status | Evidence / limit |
|---|---|---|
| Monitoring | Partial | Prometheus text endpoint from real DB/queue/outbox state. No scraper/dashboards in-repo. |
| Logging | Partial (improved) | JSON formatter + privacy redaction; correlation ID now flows into every record via `ContextVar` + filter (this change; previously always `none`). |
| Distributed Tracing | Partial | Langfuse OTel for AI paths only; Sentry traces sampled at 0. No HTTP/DB auto-instrumentation. |
| Metrics | Partial | Real gauges (uptime, DB/worker/storage, queue, outbox, breakers, SLO budgets). A hardcoded always-`1` invariant gauge was **removed** in this change. No HTTP histograms yet. |
| Alerts | Missing | Burn-rate thresholds + `AlertSeverity` enum exist but nothing dispatches. Wire Alertmanager/webhook before claiming alerting. |
| SLOs / SLIs | Partial | 5 SLOs defined; 3 fed in prod (availability, sweep latency, retention). `decision_integrity`/`false_accept_rate` have no prod recorders → permanently `NO_DATA`. |
| Error Budgets | Partial | Rolling-window accounting exported as metrics; in-process only (lost on restart, per-replica divergence). |
| Observability | Partial | Logs + metrics + SLO + Langfuse endpoints; `/slos` and `/circuit-breakers` are now **staff-authenticated** (this change; were anonymous). `/metrics` stays scrapable/unauthenticated by Prometheus convention — network-restrict it at the host/Caddy layer. |
| Production Incidents | Implemented | SEV-1..4 matrix with SLAs in `docs/OPERATIONS_RUNBOOK.md`. |
| On-Call | Partial | Escalation roles named; no roster, schedule, or paging tool. |
| Postmortems | Implemented (this change) | Template + process added: `docs/operations/POSTMORTEM_TEMPLATE.md`, linked from the runbook. |
| Latency / Throughput / P99 / Tail Latency | Partial | Sweep-latency SLO fed from worker (binary >2500 ms bad-event). No HTTP duration histogram/P99 — add request-duration middleware before quoting tail latency. |

## 5. Security

| Concern | Status | Evidence / limit |
|---|---|---|
| Secrets Management | Partial (improved) | Compose `${VAR:?…}` fail-closed for DB/JWT keys; `RECEIPT_SIGNING_KEY` now also required in prod. Provider secrets (Clerk/Firebase/Google/Sentry/Langfuse/sync/backup keys) are now passed through prod Compose instead of being silently dropped (this change). No vault/KMS. |
| IAM | Implemented (in-app) | RBAC `require_roles` + department scoping + FORCE-RLS with least-privilege DB roles. Cloud IAM N/A (no cloud layer). |
| OAuth | Partial | Delegated only: Clerk RS256/JWKS, Firebase revocation checks, Google audience/issuer verification. No own auth-code server (by design). |
| JWT Rotation | Partial | Session-generation rotation/revocation + `token_version` kill-switch. Signing-key rotation is all-or-nothing (no `kid`/dual-key `SECRET_KEY_PREVIOUS`). |
| TLS | Implemented (edge) | Caddy ACME + HSTS; app HSTS in prod. Internal hops are plaintext HTTP on the private Compose network. |
| Encryption at Rest | Partial | Backups AES-256-GCM, MFA Fernet, mobile SQLCipher. Postgres/frame volumes rely on host disk encryption. |
| Encryption in Transit | Partial | HTTPS edge + Cloudinary `secure=True`. Postgres URLs should carry `sslmode=require` (example updated; enforce in `build_engine` for managed PG). |
| WAF | Missing | No ModSecurity/Cloudflare ruleset; Caddy header/proxy rules only. |
| DDoS Protection | Partial | App rate limits + payload caps; no edge shielding or connection limits. |
| CORS | Partial (improved) | Explicit allowlist; wildcard methods/headers with credentials replaced by the actually-used set (this change). `.env.example` now documents the real `ALLOWED_ORIGINS` JSON variable (the old `CORS_ORIGINS` example was never read); prod Compose sets it from `APP_DOMAIN`. |
| CSRF | Implemented (BFF) | Same-origin + `Sec-Fetch-Site` checks, HttpOnly `SameSite=Lax` cookie. Direct API is Bearer-header (not cookie-ambient). |
| SQL Injection | Implemented | Bound parameters throughout, incl. RLS `set_config`; sole f-string SQL uses inspector-quoted identifiers in the backup script. |
| XSS | Partial (improved) | API now sends `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'` + `nosniff`/`DENY`; deprecated `X-XSS-Protection` dropped. Admin console still has one static inline theme script — a console-wide CSP needs a nonce/static-file refactor. |
| SSRF | Implemented | HTTPS + Cloudinary-suffix allowlist + private-IP blocking with redirect re-validation; residual DNS-TOCTOU bounded by the allowlist. Clerk host-pinned. |

## 6. DR & network

| Concern | Status | Evidence / limit |
|---|---|---|
| Disaster Recovery | Partial | Encrypted manual restore drill (empty-target, single-transaction), runbook RPO/RTO. |
| Backups | Partial | Real `pg_dump` + AES-256-GCM tool; **no schedule, offsite copy, or retention** — RPO ≤1 h in the runbook is currently unmet. Add an hourly backup sidecar next. Frame volume is outside the DB backup. |
| Failover | Missing | Single Postgres container (`restart: always` only). |
| DNS | Partial | Domain via env + Caddy ACME; no DNS TTL/failover or renewal-expiry procedure documented. |
| TCP vs UDP | Partial | TCP ports documented; SSE unbuffered; HTTP/3 UDP/443 now published (this change). |
| Network Partitions | Partial | Mobile offline/manual fallback, outbox relay, lease/backoff requeue; no partition-injection tests. |
| Clock Skew | Partial | TZ-safe business dates, JWT `exp` enforced; no leeway bound or NTP/skew monitoring. |
| Semantic Versioning | Partial | `/api/v1` + SHA image tags; app version strings aligned to `7.1.0` in this change (FastAPI metadata previously said `1.0.0`). |

## 7. What this change fixed (PR #55 follow-up)

1. **Sync cursor correctness** — cursors are max row keys, not wall-clock `now`; ordered pull; 500-op push cap.
2. **Security headers on early returns** — middleware registered outermost (413/415/429 now carry headers), API CSP added, default `Cache-Control: private, no-store`, deprecated `X-XSS-Protection` dropped.
3. **Telemetry auth** — `/health/slos` + `/health/circuit-breakers` require staff roles; fake always-`1` metric removed; `/metrics` limiter-exempt removed.
4. **Google login rate limiting** — `/auth/google` joins the strict IP limiter.
5. **Correlation ID in logs** — `ContextVar` + `CorrelationIdFilter`.
6. **Jittered exponential backoff** in the vision queue; bounded (200) expired-job reap.
7. **Batched retention purge** — 200-frame `SKIP LOCKED` batches, one `IN` query for existing intents, no whole-backlog lock.
8. **Indexes** — FK/filter indexes + claim-index rebuild (migration `k2v9_prod_fk_indexes`, verified up/down/up on SQLite; PG CI covers RLS suites).
9. **Bounded SLO window** (`maxlen=100_000`); **single-probe HALF_OPEN** circuit breaker; **locked gallery cache**; **SQLite WAL + busy_timeout**.
10. **BFF resilience** — 15 s upstream timeout (SSE exempt), forwards `Idempotency-Key`/`If-None-Match`/`x-correlation-id`; admin SSE no longer gives up after 5 failures.
11. **Prod config honesty** — provider secrets passed through, `RECEIPT_SIGNING_KEY` fail-closed, `ALLOWED_ORIGINS` set, HTTP/3 UDP published, CORS example fixed, token-expiry example aligned to the 60 m default.
12. **CI/CD** — Docker `type=gha` layer caching; deploy webhook bounded/retried.
13. **Postmortems** — template + runbook process (previously missing entirely).

## 8. Accepted gaps (next increments, in priority order)

1. Scheduled, offsite, retention-managed backups (+ frame volume) — unmet RPO.
2. Automated rollback + post-deploy readiness/smoke gate in CD.
3. SSE from broadcaster queues instead of 1 s DB polling; subscriber/duration caps.
4. Shared (Redis/Postgres) rate-limiter + breaker state before any multi-replica scale-out.
5. Alert dispatcher for SLO burn rates; HTTP duration/P99 instrumentation; prod recorders for the two unfed SLOs.
6. Worker-leader lock for sweeps; advisory-lock namespace separation; deadlock retry on commit/publish.
7. Unique active-profile constraint + upsert for enrollment profiles (dedup migration first).
8. Worker/admin healthchecks; drop `container_name` pins and `latest` default when replicas arrive.
9. JWT `kid` dual-key rotation (`SECRET_KEY_PREVIOUS`); Postgres `sslmode=require` enforcement.
10. WAF/edge DDoS rules and a console CSP (nonce the inline theme script).
