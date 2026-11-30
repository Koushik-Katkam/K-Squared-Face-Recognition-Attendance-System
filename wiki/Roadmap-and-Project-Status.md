# Roadmap & Operational Status

This document lays out the verified status of the K² FRS codebase, hardware operating constraints, and the planned engineering roadmap for Kakatiya University.

---

## Current Operational Status (Baseline K² FRS)

The V8 release evidence manifest records institutional approval as pending. CI and synthetic workflow tests cover software behavior. The target deployment, physical classroom evaluation and signed-device checks require their own evidence.

[Release evidence manifest](../reports/evidence/v8_release_manifest.yaml) · [Production acceptance checklist](../docs/audit/16_PRODUCTION_ACCEPTANCE_CHECKLIST.md)

## Operating Boundaries & Non-Goals

To maintain security, privacy, and realistic engineering expectations, the system explicitly enforces the following operational boundaries:

1. **No Authoritative Autonomous Punching:** The computer vision system never directly writes final attendance to student records. Faculty intervention is mandatory.
2. **No Persistent Raw Photo Storage:** Raw classroom photos are discarded post-commit to respect student privacy and conserve storage.
3. **No Centralized Cloud Processing:** System does not require external SaaS AI vendors.
4. **Denominator Invariant:** When a student has zero conducted units, attendance rate strictly renders as `N/A`, avoiding statistical bias in accreditation reporting.

---

## Pilot and rollout

The automated pilot simulation exercises manual attendance, finalization, corrections and retention using fixtures. It supplies no field measurements of recognition accuracy or faculty review time. The physical pilot requires institutional authorization, a consented cohort and an independently adjudicated attendance record.

[Pilot readiness dossier](../docs/PILOT_READINESS_DOSSIER.md) · [Controlled pilot protocol](../docs/CONTROLLED_PILOT_PROTOCOL.md)

### Phase P8: Institutional Campus-Wide Cutover (Pending pilot and sign-off)
* Provision dedicated campus hardware cluster (Intel Xeon + NVIDIA GPU).
* Expand cohort onboarding across Civil, Mechanical, EEE, and ECE departments.
* Automate semester subject offering generation based on official departmental timetables.
* Connect central Kakatiya University Student Information System (SIS) for bi-directional enrollment syncing.

