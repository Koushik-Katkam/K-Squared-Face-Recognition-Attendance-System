"""Time the job-local exact retrieval path using synthetic vectors, including prepare cost."""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.worker.adapters.recognizer_adapter import RecognizerAdapter


def benchmark(roster_size, probes, iterations):
    rng = np.random.default_rng(42)
    templates = {
        str(i): v.tolist() for i, v in enumerate(rng.normal(size=(roster_size, 128)))
    }
    queries = rng.normal(size=(probes, 128))
    adapter = object.__new__(
        RecognizerAdapter
    )  # Only the pure retrieval methods are exercised.
    timings = {"per_face_cache_lookup": [], "prepared_once_per_job": []}
    for i in range(iterations + 1):
        reference = None
        for mode, samples in timings.items():
            start = perf_counter()
            gallery = (
                adapter.prepare_roster(templates)
                if mode == "prepared_once_per_job"
                else templates
            )
            candidates = [
                adapter.search_exact_roster(query, gallery) for query in queries
            ]
            elapsed_ms = (perf_counter() - start) * 1000
            if i:
                samples.append(elapsed_ms)
            if reference is not None and candidates != reference:
                raise AssertionError("Roster search results diverged")
            reference = candidates
    return {
        "synthetic": True,
        "roster": roster_size,
        "probes": probes,
        "iterations": iterations,
        "units": "ms_per_job_retrieval_only",
        "parity": True,
        "timings": {
            mode: dict(zip(("p50", "p95", "p99"), np.percentile(times, [50, 95, 99])))
            for mode, times in timings.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roster", type=int, default=300)
    parser.add_argument("--probes", type=int, default=40)
    parser.add_argument("--iterations", type=int, default=30)
    args = parser.parse_args()
    if min(args.roster, args.probes, args.iterations) < 1:
        parser.error("All workload dimensions must be positive")
    print(json.dumps(benchmark(args.roster, args.probes, args.iterations)))
