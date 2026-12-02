"""Freeze and evaluate open-set roster thresholds from independently labeled probe scores."""

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from statistics import NormalDist

from dataset_manifest import resolve_safe_path
import numpy as np


def load(path):
    safe_path = resolve_safe_path(path, label="scores manifest")
    raw = safe_path.read_bytes()
    data = json.loads(raw)
    for key in ("model_sha256", "gallery_protocol", "label_version"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"Missing {key}")
    if len(data["model_sha256"]) != 64 or any(
        x not in "0123456789abcdef" for x in data["model_sha256"]
    ):
        raise ValueError("Invalid model SHA-256")
    probes = data["probes"]
    seen = set()
    for r in probes:
        if not r["probe_id"] or r["probe_id"] in seen or not r["capture_group"]:
            raise ValueError("Duplicate probe or missing capture group")
        seen.add(r["probe_id"])
        if not isinstance(r["candidate"], str) or not r["candidate"]:
            raise ValueError("Candidate ID required")
        if r["truth"] is not None and (
            not isinstance(r["truth"], str) or not r["truth"]
        ):
            raise ValueError(
                "Truth must identify a roster member or be null for an unknown person"
            )
        if not -1 <= r["second_score"] <= r["score"] <= 1:
            raise ValueError("Invalid top-two cosine scores")
    if not any(r["truth"] is None for r in probes) or not any(
        r["truth"] is not None for r in probes
    ):
        raise ValueError("Both known and unknown probes are required")
    return data, hashlib.sha256(raw).hexdigest()


def wilson_interval(events, total):
    z = NormalDist().inv_cdf(0.975)
    rate = events / total
    scale = 1 + z * z / total
    center = (rate + z * z / (2 * total)) / scale
    radius = z * math.sqrt((rate * (1 - rate) + z * z / (4 * total)) / total) / scale
    return [max(0.0, center - radius), min(1.0, center + radius)]


def metrics(rows, threshold, margin):
    c = Counter()
    for r in rows:
        known = r["truth"] is not None
        c["known" if known else "unknown"] += 1
        accept = r["score"] >= threshold and r["score"] - r["second_score"] >= margin
        if accept:
            c[
                "correct"
                if known and r["candidate"] == r["truth"]
                else "wrong_known"
                if known
                else "accepted_unknown"
            ] += 1
    return {
        "known": c["known"],
        "unknown": c["unknown"],
        "correct": c["correct"],
        "wrong_known": c["wrong_known"],
        "accepted_unknown": c["accepted_unknown"],
        "correct_identification_rate": c["correct"] / c["known"],
        "unknown_false_identification_rate": c["accepted_unknown"] / c["unknown"],
        "known_correct_wilson95": wilson_interval(c["correct"], c["known"]),
        "unknown_false_identification_wilson95": wilson_interval(
            c["accepted_unknown"], c["unknown"]
        ),
        "review_count": len(rows)
        - c["correct"]
        - c["wrong_known"]
        - c["accepted_unknown"],
    }


def fingerprints(data, field):
    # Persist hashes of opaque evaluation IDs so a held-out run can reject overlap.
    return sorted(
        {hashlib.sha256(r[field].encode()).hexdigest() for r in data["probes"]}
    )


def protocol(data):
    return {
        key: data[key] for key in ("model_sha256", "gallery_protocol", "label_version")
    }


def calibrate(data, digest, target_far, margins):
    if not 0 <= target_far < 1 or not margins or any(not 0 <= m <= 2 for m in margins):
        raise ValueError("Invalid acceptance target or margin")
    rows = data["probes"]
    budget = math.floor(target_far * sum(r["truth"] is None for r in rows))
    best = None
    for margin in margins:
        impostors = sorted(
            (
                r["score"]
                for r in rows
                if r["truth"] is None and r["score"] - r["second_score"] >= margin
            ),
            reverse=True,
        )
        # Inclusive score comparison: ties at the first disallowed value must be rejected.
        threshold = (
            float(np.nextafter(impostors[budget], np.inf))
            if len(impostors) > budget
            else -1.0
        )
        # Above this floor, removing false known-person assignments is a valid tie breaker
        # until it costs a correct assignment.
        correct_scores = [
            r["score"]
            for r in rows
            if r["truth"] is not None
            and r["candidate"] == r["truth"]
            and r["score"] >= threshold
            and r["score"] - r["second_score"] >= margin
        ]
        threshold = (
            min(correct_scores) if correct_scores else float(np.nextafter(1.0, np.inf))
        )
        counts = metrics(rows, threshold, margin)
        ranking = (
            counts["correct"],
            -counts["wrong_known"],
            -counts["accepted_unknown"],
            threshold,
            margin,
        )
        if best is None or ranking > best[0]:
            best = ranking, threshold, margin, counts
    _, threshold, margin, counts = best
    return {
        "protocol": protocol(data),
        "calibration_digest": digest,
        "split": "calibration",
        "target_far": target_far,
        "threshold": threshold,
        "margin": margin,
        "counts": counts,
        "production_approved": False,
        "calibration_probe_ids": fingerprints(data, "probe_id"),
        "calibration_groups": fingerprints(data, "capture_group"),
    }


def evaluate(policy, data, digest):
    if (
        data.get("split") != "holdout"
        or policy["protocol"] != protocol(data)
        or digest == policy["calibration_digest"]
    ):
        raise ValueError(
            "Holdout split and matching frozen evaluation protocol required"
        )
    for key, field in (
        ("calibration_probe_ids", "probe_id"),
        ("calibration_groups", "capture_group"),
    ):
        if set(policy[key]).intersection(fingerprints(data, field)):
            raise ValueError("Calibration and holdout overlap")
    return {
        "holdout_digest": digest,
        "calibration_digest": policy["calibration_digest"],
        "threshold": policy["threshold"],
        "margin": policy["margin"],
        "production_approved": False,
        "counts": metrics(data["probes"], policy["threshold"], policy["margin"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    fit = command.add_parser("calibrate")
    fit.add_argument("--target-far", type=float, required=True)
    fit.add_argument("--margins", type=float, nargs="+", required=True)
    score = command.add_parser("evaluate")
    score.add_argument("--policy", type=Path, required=True)
    for mode in (fit, score):
        mode.add_argument("--scores", type=Path, required=True)
        mode.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    scores_path = resolve_safe_path(args.scores, label="scores manifest")
    output_path = resolve_safe_path(args.output, label="output path")
    data, digest = load(scores_path)
    if args.command == "calibrate":
        if data.get("split") != "calibration":
            parser.error("A calibration manifest is required")
        result = calibrate(data, digest, args.target_far, args.margins)
    else:
        policy_path = resolve_safe_path(args.policy, label="policy path")
        result = evaluate(json.loads(policy_path.read_text(encoding="utf-8")), data, digest)
    with output_path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
