#!/usr/bin/env python3
"""
K² FRS — Production Release & Deployment Smoke Test.
Reference: K2_FRS_V8_Production_Upgrade_Blueprint.md §12.3 & §14.1 (Test T01-T12)

Executes an external smoke probe against a target deployment:
1. Verifies HTTP/HTTPS connectivity and TLS headers.
2. Checks /health/liveness (process alive).
3. Checks /health/readiness (database + model runtime ready).
4. Verifies /api/v1/demo is unmounted / disabled in production mode.
5. Verifies Prometheus /health/metrics exposition.
6. Exercises authentication endpoint validation.
"""

import ipaddress
import os
import re
import socket
import sys
import argparse
from urllib.parse import urlsplit, urlunsplit
import requests

_ALLOWED_PROBES = {
    "liveness": ("GET", "/api/v1/health/liveness"),
    "readiness": ("GET", "/api/v1/health/readiness"),
    "demo": ("GET", "/api/v1/demo/models"),
    "metrics": ("GET", "/api/v1/health/metrics"),
    "login": ("POST", "/api/v1/auth/login"),
}
_SAFE_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_DEFAULT_PROD_HOSTS = ("api.frs.kucet.ac.in",)
_DEFAULT_NONPROD_HOSTS = ("localhost", "127.0.0.1")
_METADATA_HOSTS = frozenset({"metadata", "metadata.google.internal"})


def _is_cgnat_or_metadata_v4(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # Block RFC 6598 shared/carrier-grade NAT range (100.64.0.0/10) used by cloud metadata endpoints.
    return ip_obj.version == 4 and 0x64400000 <= int(ip_obj) <= 0x647FFFFF


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, *, is_production: bool) -> bool:
    if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified or _is_cgnat_or_metadata_v4(ip_obj):
        return True
    if is_production and not ip_obj.is_global:
        return True
    return False


def _allowed_host_map(*, is_production: bool) -> dict[str, str]:
    hosts = list(_DEFAULT_PROD_HOSTS)
    if not is_production:
        hosts.extend(_DEFAULT_NONPROD_HOSTS)
    extra = os.getenv("K2_SMOKE_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        cleaned = item.strip().lower().rstrip(".")
        if cleaned and _SAFE_HOSTNAME_RE.fullmatch(cleaned):
            hosts.append(cleaned)
    return {host: host for host in hosts}


def _validate_target_origin(base_url: str, *, is_production: bool) -> tuple[str, str, str]:
    """Validate probe origin scheme, host, port, and base path against explicit allowlist."""
    parsed = urlsplit(base_url.strip())
    scheme = "https" if parsed.scheme == "https" else ("http" if not is_production and parsed.scheme == "http" else "")
    if not scheme:
        raise ValueError(f"Disallowed URL scheme '{parsed.scheme}'")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Target URL must be a plain origin without credentials, query, or fragment")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname or not _SAFE_HOSTNAME_RE.fullmatch(hostname) or hostname in _METADATA_HOSTS:
        raise ValueError("Invalid or disallowed target hostname")

    allowed_hosts = _allowed_host_map(is_production=is_production)
    canonical_host = allowed_hosts.get(hostname)
    if canonical_host is None:
        raise ValueError("Target hostname is not in the configured K2_SMOKE_ALLOWED_HOSTS allowlist")

    if is_production and (
        canonical_host == "localhost"
        or canonical_host.endswith(".localhost")
        or canonical_host.endswith(".local")
        or canonical_host.endswith(".internal")
    ):
        raise ValueError("Local/internal hostnames are forbidden for production probes")

    port = parsed.port
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Invalid port")

    # Reject link-local / cloud metadata IPs unconditionally, and non-global IPs in production.
    try:
        literal_ip = ipaddress.ip_address(canonical_host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_forbidden_ip(literal_ip, is_production=is_production):
            raise ValueError(f"Disallowed target IP address: {literal_ip}")
    else:
        try:
            addr_info = socket.getaddrinfo(canonical_host, port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError:
            addr_info = []
        for entry in addr_info:
            resolved_str = str(entry[4][0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(resolved_str)
            except ValueError:
                continue
            if _is_forbidden_ip(resolved_ip, is_production=is_production):
                raise ValueError(f"Target hostname resolved to disallowed IP address: {resolved_ip}")

    if parsed.path not in ("", "/"):
        raise ValueError("Target URL must not include a path prefix")
    base_path = ""
    netloc = f"[{canonical_host}]" if ":" in canonical_host else canonical_host
    if port is not None:
        netloc = f"{netloc}:{int(port)}"
    return scheme, netloc, base_path


def _send_probe(origin: tuple[str, str, str], probe_key: str) -> requests.Response:
    method, route_path = _ALLOWED_PROBES[probe_key]
    scheme, netloc, base_path = origin
    target_url = urlunsplit((scheme, netloc, f"{base_path}{route_path}", "", ""))
    if method == "POST":
        return requests.post(target_url, json={}, timeout=5, allow_redirects=False)
    return requests.get(target_url, timeout=5, allow_redirects=False)


def run_smoke_test(base_url: str, is_production: bool = True) -> bool:
    print("=" * 60)
    print(f"K² FRS Release Smoke Test — Target: {base_url}")
    print(f"Mode: {'PRODUCTION' if is_production else 'DEVELOPMENT/STAGING'}")
    print("=" * 60)

    try:
        origin = _validate_target_origin(base_url, is_production=is_production)
    except ValueError as exc:
        print(f"[FAIL] Unsafe or invalid target origin: {exc}")
        return False
    passed = True

    # 1. Liveness Probe
    try:
        resp = _send_probe(origin, "liveness")
        payload = resp.json()
        if is_production and not resp.headers.get("Strict-Transport-Security"):
            print("[FAIL] Missing production HSTS header")
            passed = False
        if resp.status_code == 200 and payload.get("success") is True and payload.get("data", {}).get("status") == "ALIVE":
            print("[PASS] /health/liveness -> HTTP 200 (Alive)")
        else:
            print(f"[FAIL] /health/liveness -> HTTP {resp.status_code}: {resp.text}")
            passed = False
    except Exception as exc:
        print(f"[FAIL] /health/liveness connection error: {exc}")
        passed = False

    # 2. Readiness Probe
    try:
        resp = _send_probe(origin, "readiness")
        payload = resp.json()
        data = payload.get("data", {})
        production_ready = (
            data.get("worker_heartbeat", {}).get("alive") is True
            and data.get("model_registry", {}).get("detector_approved") is True
            and data.get("model_registry", {}).get("recognizer_approved") is True
        )
        if (resp.status_code == 200 and payload.get("success") is True
                and data.get("status") == "READY" and data.get("database") == "CONNECTED"
                and data.get("models_runtime", {}).get("runtime_ready") is True
                and (production_ready or not is_production)):
            print(f"[PASS] /health/readiness -> HTTP 200 (DB: {data.get('database')}, Models: {data.get('models_runtime', {}).get('runtime_ready')})")
        else:
            print(f"[FAIL] /health/readiness -> HTTP {resp.status_code}: {resp.text}")
            passed = False
    except Exception as exc:
        print(f"[FAIL] /health/readiness connection error: {exc}")
        passed = False

    # 3. Demo Route Unmount Verification (Blueprint R09)
    try:
        resp = _send_probe(origin, "demo")
        if is_production:
            if resp.status_code == 404:
                print("[PASS] /api/v1/demo/models -> HTTP 404 (Safely unmounted in production)")
            else:
                print(f"[FAIL] /api/v1/demo/models -> HTTP {resp.status_code} (Should be 404 in production)")
                passed = False
        else:
            print(f"[INFO] /api/v1/demo/models -> HTTP {resp.status_code} (Active in non-production mode)")
    except Exception as exc:
        print(f"[FAIL] Demo route probe error: {exc}")
        passed = False

    # 4. Metrics Probe
    try:
        resp = _send_probe(origin, "metrics")
        if resp.status_code == 200 and "frs_uptime_seconds" in resp.text:
            print("[PASS] /health/metrics -> HTTP 200 (Prometheus metrics exposed)")
        else:
            print(f"[FAIL] /health/metrics -> HTTP {resp.status_code}")
            passed = False
    except Exception as exc:
        print(f"[FAIL] /health/metrics connection error: {exc}")
        passed = False

    # 5. Auth Ingress Validation (Reject empty credentials)
    try:
        resp = _send_probe(origin, "login")
        if resp.status_code in [400, 422]:
            print(f"[PASS] /api/v1/auth/login schema validation -> HTTP {resp.status_code} (Rejected empty credentials)")
        else:
            print(f"[FAIL] /api/v1/auth/login -> Unexpected HTTP {resp.status_code}")
            passed = False
    except Exception as exc:
        print(f"[FAIL] Auth endpoint connection error: {exc}")
        passed = False

    print("=" * 60)
    if passed:
        print("ALL RELEASE SMOKE CHECKS PASSED.")
    else:
        print("RELEASE SMOKE CHECKS ENCOUNTERED FAILURES.")
    print("=" * 60)
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="K² FRS Release Smoke Test")
    parser.add_argument(
        "--url",
        default=os.getenv("PROD_API_URL", "http://localhost:8000"),
        help="Base URL of deployed FRS control plane",
    )
    parser.add_argument(
        "--non-prod",
        action="store_true",
        help="Run in development/staging mode (demo routes permitted)",
    )
    args = parser.parse_args()
    success = run_smoke_test(args.url, is_production=not args.non_prod)
    sys.exit(0 if success else 1)
