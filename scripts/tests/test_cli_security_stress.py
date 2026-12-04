"""Adversarial security and high-volume stress tests for CLI scripts (CWE-22, CWE-88, CWE-918)."""

import hashlib
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch
from zipfile import ZipFile

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RESEARCH_DIR = REPO_ROOT / "research" / "k2_ufin"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

from dataset_manifest import resolve_safe_path
from scripts import scan_biometric_artifacts, smoke_release


ADVERSARIAL_TRAVERSAL_PATHS = [
    "",
    "../../etc/passwd",
    "../../../Windows/System32/drivers/etc/hosts",
    "foo/../../etc/shadow",
    "valid\x00.json",
    "/etc/passwd",
    "C:\\Windows\\System32\\config\\SAM",
]

ADVERSARIAL_GIT_REVISIONS = [
    "",
    "-rf",
    "--upload-pack=sh",
    "--exec=id",
    "-n1",
    "HEAD;id",
    "HEAD&&whoami",
    "HEAD|cat",
    "HEAD$(id)",
    "HEAD`id`",
    "HEAD\n--flag",
    "HEAD\x00",
    "HEAD missing",
    "a" * 300,
]

ADVERSARIAL_SSRF_ORIGINS_PROD = [
    "http://api.frs.kucet.ac.in",
    "file:///etc/passwd",
    "ftp://example.com",
    "https://localhost:8000",
    "https://127.0.0.1:8000",
    "https://[::1]:8000",
    "https://169.254.169.254",
    "https://10.0.0.5:8443",
    "https://192.168.1.10",
    "https://172.16.0.1",
    "https://0.0.0.0",
    "https://metadata.google.internal",
    "https://db.internal:8000",
    "https://printer.local",
    "https://user:secret@api.frs.kucet.ac.in",
    "https://api.frs.kucet.ac.in?next=http://169.254.169.254",
    "https://api.frs.kucet.ac.in#fragment",
    "https://api.frs.kucet.ac.in/../../etc/passwd",
    "https://untrusted.attacker.invalid",
]


@pytest.mark.parametrize("bad_path", ADVERSARIAL_TRAVERSAL_PATHS)
def test_resolve_safe_path_rejects_traversal_and_outside_roots(bad_path: str):
    if bad_path == "/etc/passwd" and sys.platform == "win32":
        # Outside workspace root on another hierarchy still fails allowed anchor check.
        pass
    with pytest.raises(ValueError):
        resolve_safe_path(bad_path, label="test path")


def test_calibrate_identification_high_volume_and_path_guard(tmp_path: Path):
    import calibrate_identification as cal

    with pytest.raises(ValueError):
        cal.load(Path("../../etc/passwd"))

    probes = []
    for idx in range(2000):
        is_known = idx % 2 == 0
        probes.append(
            {
                "probe_id": f"cal-{idx}",
                "capture_group": f"grp-{idx % 40}",
                "truth": f"stu-{idx % 100}" if is_known else None,
                "candidate": f"stu-{idx % 100}",
                "score": 0.92 if is_known else 0.35 + (idx % 20) * 0.01,
                "second_score": 0.20,
            }
        )
    scores_file = tmp_path / "cal_scores.json"
    scores_file.write_text(
        json.dumps(
            {
                "model_sha256": "a" * 64,
                "gallery_protocol": "stress-v1",
                "label_version": "v1",
                "split": "calibration",
                "probes": probes,
            }
        ),
        encoding="utf-8",
    )

    data, digest = cal.load(scores_file)
    policy = cal.calibrate(data, digest, target_far=0.01, margins=[0.0, 0.05, 0.1])
    assert policy["counts"]["known"] == 1000
    assert policy["counts"]["unknown"] == 1000
    assert policy["counts"]["accepted_unknown"] <= 10


def test_ml_scripts_reject_traversal_when_torch_present():
    torch = pytest.importorskip("torch")
    import train_stage_a
    import train_stage_b_scratch

    assert torch is not None
    with pytest.raises(ValueError):
        train_stage_a.read_manifest(Path("../../etc/passwd"))
    with pytest.raises(ValueError):
        train_stage_b_scratch.ONNXTeacherModel("../../etc/passwd")
    with pytest.raises(ValueError):
        train_stage_b_scratch.train_stage_b(
            epochs=1,
            batch_size=2,
            synthetic_smoke_test=True,
            output_dir=Path("../../etc/k2_escape"),
        )


def test_export_stage_a_rejects_traversal_when_onnx_present(tmp_path: Path):
    pytest.importorskip("torch")
    pytest.importorskip("onnxruntime")
    import export_stage_a

    with pytest.raises(ValueError):
        export_stage_a.export(Path("../../etc/passwd"), tmp_path, 320)
    with pytest.raises(ValueError):
        export_stage_a.export(tmp_path / "ckpt.pt", Path("../../etc/k2_escape"), 320)


@pytest.mark.parametrize("bad_rev", ADVERSARIAL_GIT_REVISIONS)
def test_scan_biometric_artifacts_rejects_command_injection(bad_rev: str):
    with pytest.raises(ValueError):
        scan_biometric_artifacts.main(bad_rev)
    with pytest.raises(ValueError):
        scan_biometric_artifacts.scan_tree(bad_rev, {}, set())


def test_scan_archive_stress_many_entries_and_oversized_json(tmp_path: Path):
    archive = tmp_path / "stress.apk"
    with ZipFile(archive, "w") as zf:
        for idx in range(250):
            zf.writestr(f"assets/meta_{idx}.json", json.dumps({"index": idx, "ok": True}))
        # Oversized JSON beyond MAX_JSON_BYTES triggers fail-closed review candidate
        zf.writestr("assets/huge_blob.json", '{"payload":"' + ("x" * (16 * 1024 * 1024 + 32)) + '"}')

    assert scan_biometric_artifacts.scan_archive(archive) == 1


@pytest.mark.parametrize("bad_origin", ADVERSARIAL_SSRF_ORIGINS_PROD)
def test_smoke_release_blocks_ssrf_and_insecure_prod_origins(bad_origin: str):
    with patch("scripts.smoke_release.requests.get") as mock_get, patch(
        "scripts.smoke_release.requests.post"
    ) as mock_post:
        assert smoke_release.run_smoke_test(bad_origin, is_production=True) is False
        mock_get.assert_not_called()
        mock_post.assert_not_called()


def test_smoke_release_non_prod_allows_localhost_but_still_blocks_metadata():
    with patch("scripts.smoke_release.requests.get") as mock_get, patch(
        "scripts.smoke_release.requests.post"
    ) as mock_post:
        assert smoke_release.run_smoke_test("http://169.254.169.254", is_production=False) is False
        assert smoke_release.run_smoke_test("file:///etc/passwd", is_production=False) is False
        mock_get.assert_not_called()
        mock_post.assert_not_called()

    origin = smoke_release._validate_target_origin("http://localhost:8000", is_production=False)
    assert origin == ("http", "localhost:8000", "")
    prod_origin = smoke_release._validate_target_origin("https://api.frs.kucet.ac.in", is_production=True)
    assert prod_origin == ("https", "api.frs.kucet.ac.in", "")


SMOKE_ADDRESS_POLICY_CASES = [
    # (ip_addr, is_production, expected_allowed)
    ("93.184.216.34", True, True),
    ("93.184.216.34", False, True),
    ("10.0.0.5", True, False),
    ("10.0.0.5", False, True),
    ("192.168.1.10", True, False),
    ("192.168.1.10", False, True),
    ("172.16.0.1", True, False),
    ("172.16.0.1", False, True),
    ("127.0.0.1", True, False),
    ("127.0.0.1", False, True),
    ("169.254.169.254", True, False),
    ("169.254.169.254", False, False),
    ("0.0.0.0", True, False),
    ("0.0.0.0", False, False),
    ("224.0.0.1", True, False),
    ("224.0.0.1", False, False),
    # RFC 6598 CGNAT (100.64.0.0/10) boundaries and immediate neighbors
    ("100.63.255.255", True, True),
    ("100.63.255.255", False, True),
    ("100.64.0.0", True, False),
    ("100.64.0.0", False, False),
    ("100.127.255.255", True, False),
    ("100.127.255.255", False, False),
    ("100.128.0.0", True, True),
    ("100.128.0.0", False, True),
]


@pytest.mark.parametrize(("resolved_ip", "is_production", "expected_allowed"), SMOKE_ADDRESS_POLICY_CASES)
def test_smoke_release_resolved_hostname_address_policy(
    monkeypatch: pytest.MonkeyPatch,
    resolved_ip: str,
    is_production: bool,
    expected_allowed: bool,
):
    host = "smoke-policy.example.edu"
    monkeypatch.setenv("K2_SMOKE_ALLOWED_HOSTS", host)
    fake_addr_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (resolved_ip, 443))]
    with patch("scripts.smoke_release.socket.getaddrinfo", return_value=fake_addr_info):
        if expected_allowed:
            assert smoke_release._validate_target_origin(f"https://{host}", is_production=is_production) == (
                "https",
                host,
                "",
            )
        else:
            with pytest.raises(ValueError, match="disallowed IP"):
                smoke_release._validate_target_origin(f"https://{host}", is_production=is_production)


@pytest.mark.parametrize(("ip_literal", "is_production", "expected_allowed"), SMOKE_ADDRESS_POLICY_CASES)
def test_smoke_release_ip_literal_address_policy(
    monkeypatch: pytest.MonkeyPatch,
    ip_literal: str,
    is_production: bool,
    expected_allowed: bool,
):
    monkeypatch.setenv("K2_SMOKE_ALLOWED_HOSTS", ip_literal)
    if expected_allowed:
        assert smoke_release._validate_target_origin(f"https://{ip_literal}", is_production=is_production) == (
            "https",
            ip_literal,
            "",
        )
    else:
        with pytest.raises(ValueError, match="Disallowed target IP"):
            smoke_release._validate_target_origin(f"https://{ip_literal}", is_production=is_production)
