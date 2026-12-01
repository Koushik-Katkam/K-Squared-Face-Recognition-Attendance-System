# V9 full-sprint evidence

This record reconciles work on `feat/v9-roadmap-security-and-parity` with the project source **Untitled 3.md**. The sprint starts at `a79a68e`. The [engineering inventory](../../engineering/FRS-checklist-coverage.md) retains the earlier checklist IDs. This record lists branch changes, executed checks, and open acceptance gates.

## Part I immediate corrections

| Blueprint ID | Branch evidence |
| --- | --- |
| NEW-63 through NEW-65 | Android build commands run after checkout. The release gate checks the exact SHA against successful CI and security workflows on the canonical repository. Required check contexts and providers are validated before publishing. The release job pins Flutter and checks its lockfile, scans the APK for biometric artifacts, and verifies the institutional signature. |
| NEW-66 | PostgreSQL timetable and substitution policies scope faculty to effective assignments. Scheduled attendance adds a slot reference and database safeguards for one session per slot and date. |
| NEW-67 | Class pack generation selects embeddings compatible with the pinned model and profile namespace. |
| NEW-68 | Individual consent revisions record the notice, purpose and decision. Eligibility changes propagate to galleries, queued recognition and signed packs. |
| NEW-69 | The teacher client scopes offline matching to the signed pack's account, offering, model and lease. |
| NEW-70 and NEW-71 | Deletion jobs are stored durably before removing assets. A fenced claim binds a worker to each attempt. |
| NEW-72 | Worker queue mutations are fenced by a lease. Workers renew live leases and stale attempts cannot publish an authoritative result. |
| NEW-73 and NEW-74 | The teacher client retains encrypted local state across restarts. Background synchronization and secure storage still require physical-device validation. |
| NEW-75 | The encrypted archive restores transactionally into an empty database. An explicit option restores archived grants for the approved role topology. |
| NEW-76 | Pack transfer, capture, upload and review expose reportable milestones. Indeterminate work uses an indeterminate indicator. |

## Part II privacy, authentication and database

| Requirement | Evidence and remaining acceptance |
| --- | --- |
| PRIV-01 through PRIV-08 | The feature branch's reachable Git history contains 55 trees at the sprint baseline. The scan found 11 historical JSON artifact candidates by protected path, with recognized numeric embedding structures in four. The current baseline tree had zero candidates. Institutional review must establish data ownership and scope across other refs, forks, releases, APKs, images, caches and telemetry. Access changes, credential rotation and historical removal remain under the incident owner. |
| PRIV-09 and PRIV-10 | The tracked-tree scanner and the release APK scanner report only path hashes. The [data inventory](BIOMETRIC_DATA_AND_CONTAINMENT.md) describes storage and retention paths. |
| PRIV-11 through PRIV-18 | Consent history, manual attendance, online exclusion and cache expiry are covered by the application paths. A disconnected device can hold earlier signed data until its lease expires. |
| PRIV-19 through PRIV-24 | Durable deletion and scoped evidence cover live records. Backup expiry is subject to its retention schedule. The student portal exposes consent history and correction workflows. |
| PRIV-25 and PRIV-26 | Custodian appointment, legal decisions, and institutional approval require the institution. |
| Authentication | Real sign-in, account codes, session inventory and rotation, strict token purpose, and scoped SSE are implemented. This sprint adds encrypted authenticator enrollment, one-use recovery codes, audited password changes, and a technical operator role limited to its own account and system health. [Enrollment and enforcement](../../operations/ACCOUNT_SECURITY.md) requires an institution-held key. |
| PostgreSQL and RLS | The application uses restricted runtime roles. The sprint adds restrictive protections for technical operators, scoped outbox policies, and schedule integrity. PostgreSQL test evidence applies to the documented test roles and schemas. |

## Additional implementation

- **Academic attendance** binds scheduled sessions to a unique timetable occurrence, detects campus-wide scheduling conflicts, and supports photo-free roll call with the same review, commit, and signed receipt as a capture session.
- **Teacher mobile** saves encrypted drafts and photos by account, restores an interrupted sweep, tracks individual upload acknowledgements, and preserves faculty decisions for synchronization.
- **Web reporting** loads scoped course offerings and terms, shows the conducted-unit denominator, and audits CSV, Excel, and correction exports. Excel lists the latest receipt for finalized sessions.
- **Recognition research** adds reproducible Stage A training, detector export and comparison, Stage B distillation, and separate open-set calibration and evaluation. Synthetic results remain research evidence.

## Executed verification

| Area | Result |
| --- | --- |
| Backend and PostgreSQL 16 | 289 passed, 15 skipped with reasons below. The suite applied the full migration chain to a clean database and used restricted API and worker roles for capture, concurrent attendance, code redemption, queue, and outbox tests. |
| Running API and worker | Separate application and worker processes reached strict staging readiness HTTP 200 with local storage and approved model hashes. A restricted faculty account created a session, uploaded a synthetic frame, received a processing result from the restricted worker, and committed a verifiable signed receipt. The run upgraded from the previous branch's `k2v9_stream_tickets` revision. |
| PostgreSQL recovery | The encrypted backup recovered schema, a synthetic application record, and role grants into a disposable database. An operator-scoped query remained subject to RLS after restoration. |
| Browser and web build | 16 Playwright tests passed. The real Next.js and FastAPI path verified invitations, authenticator enrollment, one-use recovery login, session cookies, and logout. Production build, TypeScript, and three web unit tests passed. |
| Teacher mobile | 53 Flutter unit and widget tests passed against SDK 3.47.9. Dart analysis passed with zero issues. The signed release on a physical device is a separate gate. |
| Release hygiene | Contract parity and the canonical FastAPI OpenAPI comparison passed. actionlint passed. The offline zizmor run reported zero unsuppressed findings under the repository configuration. The staged Git tree had zero biometric artifact candidates. The archive scanner passed clean, synthetic-candidate, and invalid archive tests. |
| Research | Synthetic Stage A training ran two CPU epochs. The detector ONNX export matched all three PyTorch output heads within a maximum absolute difference below 1e-7. A separate synthetic Stage B teacher-distillation epoch ran. The exact roster search benchmark preserved candidate decisions and measured p95 from 57.68 to 2.41 ms on 300 synthetic identities × 40 queries across 30 jobs. This measures search only. |

## Remaining backend skips

| Tests | Required environment |
| --- | --- |
| `test_option1_database_embeddings.py` — `test_option1_profiles_stored_in_database`, `test_option1_embeddings_strict_l2_normalization`, `test_option1_self_similarity_identity`, `test_option1_cross_student_separability`, `test_option1_simulated_classroom_1_to_n_matching` | An authorized, read-only test gallery of consented 512-dimensional profiles at `TEST_AUTHORIZED_GALLERY_URL`. |
| `test_option3_database_embeddings.py` — `test_option3_profiles_stored_in_database`, `test_option3_embeddings_strict_l2_normalization`, `test_option3_self_similarity_identity`, `test_option3_metric_space_properties`, `test_option3_simulated_classroom_1_to_n_matching` | An authorized, read-only test gallery of consented 128-dimensional baseline profiles. |
| `test_finetuned_database_embeddings.py` — `test_finetuned_profiles_stored_in_database`, `test_finetuned_embeddings_strict_l2_normalization`, `test_finetuned_pairwise_separability` | An authorized, read-only test gallery of consented fine-tuned profiles. |
| `test_model_registry_and_inference.py::test_finetuned_model_loading_and_inference` | The corresponding optional, unpromoted ONNX artifact. |
| `test_local_e2e_acceptance_pg16.py::test_20_step_local_e2e_acceptance_on_postgresql_16` | Approved classroom enrollment and probe images. |

## Release acceptance still open

- Restricted historical incident review and verified containment across repositories, hosted artifacts, and telemetry.
- Institutional authenticator rollout, a time-limited break-glass workflow, and independent security sign-off.
- Classroom evaluation on consented data and hardware. Custom model promotion requires independent evaluation and calibration.
- Signed Android installation, scheduled background recovery, and offline recognition with approved mobile model assets on a physical handset.
- Authorized production hosting, HTTPS, operational ownership, and pilot sign-off.
