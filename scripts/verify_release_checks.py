"""Require successful checks on the selected release SHA before publishing."""

import json
import os
import subprocess


def pages(endpoint):
    output = subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", endpoint], text=True
    )
    return json.loads(output)


def verify(required, runs, statuses):
    """Use the newest matching check or legacy commit status from its issuer."""
    failures = []
    for context, app_id in required:
        matching_runs = [
            run for run in runs if run["name"] == context
            and (not app_id or run["app"]["id"] == app_id)
        ]
        results = []
        if matching_runs:
            newest = max(matching_runs, key=lambda run: run["id"])
            results.append(newest["status"] == "completed" and newest["conclusion"] == "success")
        matching_statuses = [s for s in statuses if not app_id and s["context"] == context]
        if matching_statuses:
            newest = max(matching_statuses, key=lambda status: status["id"])
            results.append(newest["state"] == "success")
        if not results or not all(results):
            failures.append(context)
    if failures:
        raise SystemExit(f"Missing or unsuccessful release checks: {', '.join(sorted(failures))}")


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["RELEASE_SHA"]
    # Optional release-only contexts supplement repository branch protection.
    required = {(name.strip(), None) for name in
                os.getenv("ADDITIONAL_REQUIRED_CHECKS", "").splitlines() if name.strip()}
    owner, name = repo.split("/")
    query = """query($owner: String!, $name: String!) {
      repository(owner: $owner, name: $name) {
        ref(qualifiedName: "refs/heads/main") {
          branchProtectionRule { requiresStatusChecks requiredStatusChecks { context app { databaseId } } }
        }
      }
    }"""
    legacy = json.loads(subprocess.check_output([
        "gh", "api", "graphql", "-f", f"query={query}",
        "-f", f"owner={owner}", "-f", f"name={name}",
    ], text=True))["data"]["repository"]["ref"]["branchProtectionRule"]
    if legacy and legacy["requiresStatusChecks"]:
        for check in legacy["requiredStatusChecks"]:
            required.add((check["context"], (check["app"] or {}).get("databaseId")))
    for page in pages(f"repos/{repo}/rules/branches/main?per_page=100"):
        for rule in page:
            if rule["type"] == "required_status_checks":
                for check in rule["parameters"]["required_status_checks"]:
                    app_id = check.get("integration_id")
                    required.add((check["context"], app_id if app_id and app_id > 0 else None))
    if required:
        runs = [r for page in pages(f"repos/{repo}/commits/{sha}/check-runs?per_page=100") for r in page["check_runs"]]
        statuses = [s for page in pages(f"repos/{repo}/commits/{sha}/statuses?per_page=100") for s in page]
        verify(required, runs, statuses)


if __name__ == "__main__":
    main()
