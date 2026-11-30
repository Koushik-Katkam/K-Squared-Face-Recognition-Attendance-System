"""Check Git tree contents for biometric artifacts without logging student data."""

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


def main(revision):
    entries = subprocess.check_output(["git", "ls-tree", "-rlz", revision]).split(b"\0")
    hits = 0
    for entry in filter(None, entries):
        metadata, path_bytes = entry.split(b"\t", 1)
        _, kind, oid, size = metadata.split()
        path = path_bytes.decode("utf-8", "surrogateescape")
        suspect = forbidden_path(path)
        if not suspect and kind == b"blob" and path.lower().endswith(".json"):
            # Large JSON data needs explicit review before shipping.
            if int(size) > 16 * 1024 * 1024:
                suspect = True
            else:
                raw = subprocess.check_output(["git", "cat-file", "blob", oid])
                try:
                    suspect = contains_template(json.loads(raw))
                except (ValueError, UnicodeDecodeError):
                    suspect = True
        if suspect:
            hits += 1
            print("Review file with path SHA-256", hashlib.sha256(path_bytes).hexdigest())
    print(f"Biometric artifact candidates requiring review: {hits}")
    return int(hits > 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "HEAD"))
