"""Check Git tree contents for biometric artifacts without logging student data."""

import argparse
import hashlib
import json
from pathlib import PurePosixPath
import subprocess
import sys


def forbidden_path(path):
    name = PurePosixPath(path.lower())
    scoped = "/" + name.as_posix()
    return (
        any(prefix in scoped for prefix in (
            "/data/enrollments/", "/data/frames/", "/assets/packs/",
            "/storage/portraits/", "/storage/frames/",
        ))
        or name.suffix in {".embedding", ".embeddings"}
        or (("embedding" in name.stem or "class_pack" in name.stem)
            and name.suffix in {".json", ".npy", ".npz", ".pkl"})
    ) and name.name not in {".gitkeep", ".gitignore"}


def contains_template(node):
    if isinstance(node, list):
        return any(contains_template(item) for item in node)
    if isinstance(node, dict):
        for key, value in node.items():
            if (key.lower() in {"embedding", "embeddings", "embedding_vector", "template_vector", "vector_data"}
                    or (key.lower() == "vector" and {"roll_number", "student_id", "full_name"} & node.keys())):
                if isinstance(value, list) and value and isinstance(value[0], (float, int, list)):
                    return True
            if contains_template(value):
                return True
    return False


def scan_tree(revision, blob_results, reported):
    entries = subprocess.check_output(["git", "ls-tree", "-rlz", revision]).split(b"\0")
    for entry in filter(None, entries):
        metadata, path_bytes = entry.split(b"\t", 1)
        _, kind, oid, size = metadata.split()
        path = path_bytes.decode("utf-8", "surrogateescape")
        suspect = forbidden_path(path)
        if not suspect and kind == b"blob" and path.lower().endswith(".json"):
            if oid not in blob_results:
                # Large JSON data needs explicit review before shipping.
                if int(size) > 16 * 1024 * 1024:
                    blob_results[oid] = True
                else:
                    raw = subprocess.check_output(["git", "cat-file", "blob", oid])
                    try:
                        blob_results[oid] = contains_template(json.loads(raw))
                    except (ValueError, UnicodeDecodeError, RecursionError):
                        blob_results[oid] = True
            suspect = blob_results[oid]
        if suspect and (path_bytes, oid) not in reported:
            reported.add((path_bytes, oid))
            print("Review path SHA-256", hashlib.sha256(path_bytes).hexdigest(),
                  "tree reference", revision)


def main(revision, *, history=False):
    revisions = [revision]
    if history:
        revisions = subprocess.check_output(
            ["git", "rev-list", "--end-of-options", revision], text=True,
        ).splitlines()
        shallow = subprocess.check_output(
            ["git", "rev-parse", "--is-shallow-repository"], text=True,
        ).strip() == "true"
        if shallow:
            print("History is shallow. Coverage ends at the local checkout boundary.")
    blob_results = {}
    reported = set()
    for item in revisions:
        scan_tree(item, blob_results, reported)
    print(f"Scanned {len(revisions)} tree(s); biometric artifact candidates: {len(reported)}")
    return int(bool(reported))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", default="HEAD")
    parser.add_argument("--history", action="store_true", help="Scan all locally reachable ancestors.")
    args = parser.parse_args()
    if args.revision.startswith("-"):
        parser.error("revision cannot begin with a hyphen")
    sys.exit(main(args.revision, history=args.history))
