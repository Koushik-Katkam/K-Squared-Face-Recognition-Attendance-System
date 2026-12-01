# Biometric data and containment

| Data | Where it moves | Current retention and deletion |
| --- | --- | --- |
| Enrollment portraits | HTTPS enrollment upload → private configured storage → authorized review and template extraction | The withdrawal flow records durable portrait deletion intents. The deletion worker records the storage provider's result. |
| Classroom frames | Faculty upload → shared private storage → restricted worker → expiry processing | The worker defaults to seven days of frame retention. Verify the configured interval and storage deletion on each target. |
| Recognition templates | Enrollment extraction → restricted PostgreSQL profiles → eligible worker galleries and signed class packs | Consent withdrawal clears stored vectors. Active online galleries consult current consent, and workers recheck it before publishing evidence. |
| Offline class packs | Signed server export → faculty device SQLCipher database → offering-scoped local matcher | Devices enforce the signed lease, account and offering. A disconnected device can retain a previously issued pack until it expires or reconnects and replaces it. |
| Consent, attendance and audit | API → PostgreSQL → role-scoped institutional review and reporting | Keep academic history and consent decisions under the institution's retention schedule. Attendance correction receipts preserve prior versions. |
| Encrypted backups | PostgreSQL export → configured backup destination → isolated restoration | A live deletion does not alter an existing backup. Apply the institution's retention schedule and reconcile live deletion decisions before restoring user access. |
| Operational telemetry | API and worker diagnostics → configured logging and telemetry systems | Confirm retention in each configured destination. Limit incident records to identifiers needed for follow-up. |

```mermaid
flowchart LR
  teacher["Faculty device"] --> api["Authenticated API"]
  student["Enrollment portal"] --> api
  api --> store["Private photo storage"]
  api --> database["PostgreSQL"]
  store --> worker["Restricted worker"]
  worker --> database
  api --> packs["Signed offline packs"]
  packs --> teacher
```

## Historical incident procedure

1. Assign an institutional incident owner. Record the affected repositories, artifacts, dates, custodians, and containment authority in a restricted incident record.
2. Preserve the provenance needed for investigation. Run `python scripts/scan_biometric_artifacts.py <ref> --history` in an approved local checkout. The report identifies candidates by path hash and commit. Check every authorized ref and document whether the checkout is shallow.
3. Inventory releases, APKs, container layers, build artifacts, caches, forks, pull requests, and review or telemetry destinations through their authorized custodians. Inspect artifacts in a restricted workspace. Do not attach portraits, templates, credentials, or student identifiers to incidents or public issues.
4. After approval, restrict access, remove affected artifacts, and rotate exposed credentials. For a Git history rewrite, coordinate branch protection, collaborators, forks, and hosting support before changing refs. Track provider confirmations and any copies outside institutional control.
5. Record live deletion, device expiry, and backup retention separately. Verify restoration and repeat the inventory after containment. Close the incident only with the institution's recorded decision.

The Git scanner covers path patterns and known JSON template shapes. Run `python scripts/scan_biometric_artifacts.py --archive <apk-or-zip>` to check archive entries and bounded JSON contents without extracting files. Arbitrary encodings, external stores, and host-managed caches require separate inspection.

For a PostgreSQL restore drill, verify the encrypted archive and restore into a new empty database. Recent archives retain grant definitions. The default restore omits those grants. Use `pg-restore --restore-privileges` for a trusted archive when the destination has the approved source roles. Verify API and worker access, rotation of restored sessions and account codes, and reconciliation of outstanding deletion requests before making the restored database available.
