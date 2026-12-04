"""Check Git trees and APK contents for biometric artifacts without logging student data."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import zipfile

MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_JSON_BYTES = 64 * 1024 * 1024
_SAFE_REVISION_RE = re.compile(r"^[A-Za-z0-9._/@^{}~:-]{1,256}$")
_SAFE_HEX_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")


def _resolve_git_revision(revision: str, *, require_commit: bool = False) -> str:
    """Validate and resolve a Git revision to an immutable lowercase hex object ID."""
    if not isinstance(revision, str) or not revision or revision.startswith("-"):
        raise ValueError("Invalid Git revision")
    if "\0" in revision or ".." in revision and not _SAFE_REVISION_RE.fullmatch(revision):
        raise ValueError("Invalid Git revision syntax")
    if not _SAFE_REVISION_RE.fullmatch(revision):
        raise ValueError("Git revision contains disallowed characters")
    if _SAFE_HEX_OID_RE.fullmatch(revision):
        return revision
    target = f"{revision}^{{commit}}" if require_commit else revision
    resolved = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", target],
        text=True,
    ).strip()
    if not _SAFE_HEX_OID_RE.fullmatch(resolved):
        raise ValueError("Resolved Git object ID is invalid")
    return resolved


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


def suspicious_json(raw):
    try:
        return contains_template(json.loads(raw))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return True


def scan_tree(revision, blob_results, reported):
    safe_revision = _resolve_git_revision(revision)
    entries = subprocess.check_output(
        ["git", "ls-tree", "-rlz", "--end-of-options", safe_revision]
    ).split(b"\0")
    for entry in filter(None, entries):
        metadata, path_bytes = entry.split(b"\t", 1)
        _, kind, oid, size = metadata.split()
        oid_str = oid.decode("ascii")
        if not _SAFE_HEX_OID_RE.fullmatch(oid_str):
            raise ValueError("Unexpected Git object ID in tree listing")
        path = path_bytes.decode("utf-8", "surrogateescape")
        suspect = forbidden_path(path)
        if not suspect and kind == b"blob" and path.lower().endswith(".json"):
            if oid not in blob_results:
                # Large JSON data needs explicit review before shipping.
                if int(size) > MAX_JSON_BYTES:
                    blob_results[oid] = True
                else:
                    raw = subprocess.check_output(["git", "cat-file", "blob", oid_str])
                    blob_results[oid] = suspicious_json(raw)
            suspect = blob_results[oid]
        if suspect and (path_bytes, oid) not in reported:
            reported.add((path_bytes, oid))
            print("Review path SHA-256", hashlib.sha256(path_bytes).hexdigest(),
                  "tree reference", safe_revision)


def scan_archive(archive):
    """Check original member names and bounded JSON contents without extracting the archive."""
    candidates = 0
    inspected_json_bytes = 0
    try:
        safe_archive = Path(archive).resolve()
        with zipfile.ZipFile(safe_archive) as artifact:
            for entry in artifact.infolist():
                if entry.is_dir():
                    continue
                name = PurePosixPath(entry.filename.lower().replace("\\", "/"))
                suspect = forbidden_path(name.as_posix()) or name.suffix in {".db", ".sqlite", ".sqlite3"}
                if not suspect and name.suffix == ".json":
                    inspected_json_bytes += entry.file_size
                    if entry.file_size > MAX_JSON_BYTES or inspected_json_bytes > MAX_ARCHIVE_JSON_BYTES:
                        suspect = True
                    else:
                        with artifact.open(entry) as stream:
                            raw = stream.read(MAX_JSON_BYTES + 1)
                        suspect = len(raw) > MAX_JSON_BYTES or suspicious_json(raw)
                if suspect:
                    candidates += 1
                    print("Review archive member SHA-256", hashlib.sha256(entry.filename.encode("utf-8")).hexdigest())
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        print("Could not complete archive inspection.", file=sys.stderr)
        return 1
    print(f"Archive biometric artifact candidates: {candidates}")
    return int(bool(candidates))


def main(revision, *, history=False):
    safe_revision = _resolve_git_revision(revision, require_commit=True)
    revisions = [safe_revision]
    if history:
        raw_revisions = subprocess.check_output(
            ["git", "rev-list", "--end-of-options", safe_revision], text=True,
        ).splitlines()
        revisions = [item.strip() for item in raw_revisions if item.strip()]
        if any(not _SAFE_HEX_OID_RE.fullmatch(item) for item in revisions):
            raise ValueError("Invalid commit hash returned by git rev-list")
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
    parser.add_argument("--archive", help="Inspect a local APK or ZIP instead of a Git tree.")
    args = parser.parse_args()
    if args.revision.startswith("-"):
        parser.error("revision cannot begin with a hyphen")
    if args.archive:
        if args.revision != "HEAD" or args.history:
            parser.error("archive inspection accepts only a local archive path")
        sys.exit(scan_archive(args.archive))
    sys.exit(main(args.revision, history=args.history))
