# Postmortem — <INCIDENT-ID> <short title>

> Copy this file to `docs/postmortems/YYYY-MM-DD-<slug>.md` for every SEV-1/SEV-2
> incident (and any SEV-3 that recurs). Link it from the incident ticket.
> Blameless: describe systems and decisions, not people. Fill every section or
> write "N/A — <why>".

- **Severity:** SEV-1 / SEV-2 / SEV-3 / SEV-4 (see `docs/OPERATIONS_RUNBOOK.md` §6)
- **Status:** Draft / Reviewed / Actions tracked
- **Incident window:** <start UTC> → <mitigated UTC> (<duration>)
- **Owner:** <name/role> · **Reviewers:** <names>
- **Detecting signal:** alert / dashboard / faculty report / probe (<name the exact signal that fired first>)

## 1. Summary

Two or three sentences: what broke, who was affected, how it ended.

## 2. Impact

- Sessions/students affected, data written or lost (none / partial / full), biometric
  data exposure (none / describe), ledger corrections required.
- SLO/error-budget effect (which SLO moved, by how much — link `/health/slos` snapshot).

## 3. Timeline (UTC)

| Time | Event |
|---|---|
| | Detection, escalation, mitigation, verification — each as its own row |

## 4. Root cause

The technical cause, with evidence (log lines, metric graphs, job ids, commit SHAs).
Distinguish trigger from underlying cause: "the trigger was X; X was possible because Y".

## 5. What went well / what went poorly

- Detection and escalation speed; runbook accuracy; failed or missing steps.

## 6. Action items

| # | Action | Type (prevent/detect/mitigate) | Owner | Due | Verification |
|---|---|---|---|---|---|
| 1 | | | | | test / drill / dashboard, not "done" |

Every SEV-1/2 needs at least one *prevent* or *detect* action with a verification
method. Link the PRs/issues that close them; an action is closed only when its
verification evidence exists.

## 7. Follow-ups to runbook/checklists

- Runbook section changed: <link> (or "none — no runbook gap")
- New alert/metric added: <link> (or "none — <why>")
- Regression test added: <link> (or "none — <why>")

## Appendix — evidence

- Dashboards/metrics snapshots, `/health/metrics` + `/health/slos` captures.
- Relevant log excerpts (redacted identifiers only — never biometric payloads).
- Commits deployed before/after (`IMAGE_TAG` SHAs), DLQ job ids, audit-event ids.
