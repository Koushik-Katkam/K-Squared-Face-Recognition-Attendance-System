"""
K² FRS — Cloudinary Object Storage and Image Management Service.
Handles authenticated Cloudinary uploads, signed URL delivery, fail-closed production
storage semantics, and SSRF-safe remote image byte fetching.
"""

from datetime import datetime, timezone
import io
import ipaddress
import logging
import os
from pathlib import Path
import re
import socket
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request
import uuid

import cloudinary
import cloudinary.uploader
from app.core.circuit_breaker import get_circuit_breaker, CircuitBreakerOpenException
from app.core.config import settings

logger = logging.getLogger(__name__)
_cloudinary_breaker = get_circuit_breaker("cloudinary-storage", failure_threshold=5, recovery_timeout=30.0)

_MAX_REMOTE_IMAGE_BYTES = 25 * 1024 * 1024
_ALLOWED_REMOTE_HOST_SUFFIXES = (".cloudinary.com", "res.cloudinary.com")


def _validate_safe_remote_url(raw_url: str) -> str:
    """Enforces HTTPS/allowlisted host checks and blocks SSRF into private/metadata IP ranges."""
    parsed = urllib.parse.urlsplit(raw_url.strip())
    if parsed.scheme != "https":
        if not (settings.ENVIRONMENT in ("development", "test") and parsed.scheme == "http"):
            raise ValueError(f"Unsupported or insecure remote image scheme '{parsed.scheme}'. HTTPS is required.")

    if parsed.username or parsed.password:
        raise ValueError("Embedded credentials in remote image URLs are prohibited.")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Remote image URL is missing a valid hostname.")

    is_allowlisted = any(
        host == suffix.lstrip(".") or host.endswith(suffix)
        for suffix in _ALLOWED_REMOTE_HOST_SUFFIXES
    )
    if not is_allowlisted:
        raise ValueError(f"Remote image host '{host}' is not in the approved object storage allowlist.")

    # Verify DNS resolution does not map to loopback, link-local, metadata, or private subnets
    try:
        addr_infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as dns_exc:
        raise ValueError(f"Unable to resolve remote image host '{host}': {dns_exc}") from dns_exc

    for family, _, _, _, sockaddr in addr_infos:
        ip_str = sockaddr[0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"SSRF blocked: remote host '{host}' resolved to non-public address {ip_str}.")

    return raw_url


class _NoPrivateRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_safe_remote_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class CloudinaryStorageService:
    _configured: bool = False

    @classmethod
    def _ensure_configured(cls, *, allow_remote_cleanup: bool = False) -> bool:
        if settings.IMAGE_STORAGE_PROVIDER != "cloudinary" and not allow_remote_cleanup:
            return False
        if cls._configured:
            return True

        creds = settings.resolved_cloudinary_credentials()
        if creds:
            cloud_name, api_key, api_secret = creds
            cloudinary.config(
                cloud_name=cloud_name,
                api_key=api_key,
                api_secret=api_secret,
                secure=True,
            )
            cls._configured = True
            logger.info("Cloudinary storage configured for cloud: %s", cloud_name)
            return True

        return False

    @classmethod
    def upload_image(
        cls,
        file_bytes: bytes,
        folder: str = "k2_frs/general",
        public_id: Optional[str] = None,
        tags: Optional[List[str]] = None,
        authenticated: bool = True,
    ) -> Dict[str, Any]:
        """
        Uploads image buffer via the explicitly configured IMAGE_STORAGE_PROVIDER.
        When IMAGE_STORAGE_PROVIDER == 'local', Cloudinary is never contacted even if credentials exist.
        Fails closed in production/staging if 'cloudinary' is selected without valid credentials.
        """
        provider = settings.IMAGE_STORAGE_PROVIDER
        is_ready = cls._ensure_configured() if provider == "cloudinary" else False
        require_cloudinary = (
            settings.ENVIRONMENT in ("production", "staging")
            and provider == "cloudinary"
        )

        if provider == "cloudinary" and is_ready:
            try:
                buf = io.BytesIO(file_bytes)
                options: Dict[str, Any] = {
                    "folder": folder,
                    "resource_type": "image",
                    "overwrite": True,
                }
                if authenticated:
                    options["type"] = "authenticated"
                if public_id:
                    options["public_id"] = public_id
                if tags:
                    options["tags"] = tags

                res = _cloudinary_breaker.call(cloudinary.uploader.upload, buf, **options)
                secure_url = res.get("secure_url") or res.get("url")
                if not secure_url:
                    raise RuntimeError("Cloudinary upload response omitted secure_url.")
                return {
                    "url": secure_url,
                    "public_id": res.get("public_id"),
                    "provider": "cloudinary",
                    "authenticated": authenticated,
                }
            except Exception as exc:
                logger.error("Cloudinary upload failed: %s", exc)
                if require_cloudinary:
                    raise RuntimeError(f"Authoritative image storage upload failed: {exc}") from exc
        elif require_cloudinary:
            raise RuntimeError("Cloudinary credentials are mandatory when IMAGE_STORAGE_PROVIDER='cloudinary' in production.")

        # Local disk storage only when local provider is selected or non-production fallback
        safe_folder = re.sub(r"[^a-zA-Z0-9_\-]", "_", folder.replace("/", "_") if folder else "default")
        safe_public_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", public_id) if public_id else uuid.uuid4().hex
        base_dir = Path(settings.STORAGE_DIR).resolve()
        local_dir = (base_dir / safe_folder).resolve()
        try:
            local_dir.relative_to(base_dir)
        except ValueError:
            raise ValueError("Path traversal detected in storage directory.")
        local_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{safe_public_id}.jpg"
        target_path = (local_dir / fname).resolve()
        try:
            target_path.relative_to(local_dir)
        except ValueError:
            raise ValueError("Path traversal detected in storage target path.")
        with open(target_path, "wb") as f:
            f.write(file_bytes)

        return {
            "url": str(target_path.resolve()),
            "public_id": fname,
            "provider": "local",
            "authenticated": authenticated,
        }

    @classmethod
    def generate_signed_url(
        cls,
        public_id: str,
        expiration_seconds: int = 3600,
    ) -> str:
        """
        Generates a short-lived cryptographically signed URL for an authenticated Cloudinary asset.
        Fails closed by raising RuntimeError instead of returning unsigned public identifiers.
        """
        if not public_id:
            raise ValueError("Cannot generate signed URL for empty public_id.")
        if not cls._ensure_configured():
            raise RuntimeError("Cloudinary is not configured; cannot issue signed asset URL.")

        try:
            import cloudinary.utils
            expires_at = int(datetime.now(timezone.utc).timestamp()) + max(60, expiration_seconds)
            url, _ = cloudinary.utils.cloudinary_url(
                public_id,
                type="authenticated",
                sign_url=True,
                secure=True,
                expires_at=expires_at,
            )
            if not url or not str(url).startswith("https://"):
                raise RuntimeError("Generated Cloudinary URL is empty or insecure.")
            return url
        except Exception as exc:
            logger.error("Failed to generate signed Cloudinary URL for '%s': %s", public_id, exc)
            raise RuntimeError(f"Signed asset delivery URL generation failed: {exc}") from exc

    @staticmethod
    def _extract_cloudinary_public_id(url_or_id: str) -> str:
        """Extracts Cloudinary public_id from a full delivery URL if needed."""
        if not (url_or_id.startswith("http://") or url_or_id.startswith("https://")):
            return url_or_id
        from urllib.parse import urlparse
        import re
        path = urlparse(url_or_id).path
        # Match /<cloud>/image/(upload|authenticated|private)/[s--sig--/][v1234/]<public_id>.<ext>
        match = re.search(r"/(?:upload|authenticated|private)/(?:s--[^/]+--/)?(?:v\d+/)?(.+?)(?:\.[a-zA-Z0-9]+)?$", path)
        return match.group(1) if match else url_or_id

    @classmethod
    def delete_image(cls, public_id_or_path: str, is_authenticated: bool = True) -> bool:
        """Physically deletes an image from Cloudinary or local disk for retention purges."""
        if not public_id_or_path:
            return False

        is_remote = public_id_or_path.startswith("http://") or public_id_or_path.startswith("https://")
        configured = cls._ensure_configured(allow_remote_cleanup=is_remote)
        if is_remote and not configured:
            return False
        if configured and (is_remote or not os.path.isabs(public_id_or_path)):
            try:
                public_id = cls._extract_cloudinary_public_id(public_id_or_path)
                options = {"type": "authenticated"} if is_authenticated else {}
                if is_remote:
                    from urllib.parse import urlsplit
                    url = urlsplit(public_id_or_path)
                    cloud = cloudinary.config().cloud_name
                    parts = url.path.lstrip("/").split("/", 3)
                    if (url.hostname != "res.cloudinary.com" or len(parts) != 4
                            or parts[:2] != [cloud, "image"] or parts[2] not in {"authenticated", "private", "upload"}
                            or public_id == public_id_or_path):
                        return False
                    options = {"type": parts[2]}
                res = _cloudinary_breaker.call(cloudinary.uploader.destroy, public_id, invalidate=True, **options)
                return res.get("result") in ("ok", "not found")
            except Exception as exc:
                logger.error("Cloudinary deletion failed (%s)", type(exc).__name__)
                return False

        base_storage = Path(settings.STORAGE_DIR).resolve()
        p = Path(public_id_or_path).resolve()
        try:
            p.relative_to(base_storage)
        except ValueError:
            logger.warning("Attempted deletion outside allowed storage directory")
            return False

        if p.exists() and p.is_file():
            try:
                p.unlink()
                return True
            except OSError as exc:
                logger.error("Local image deletion failed (%s)", type(exc).__name__)
        return False

    @classmethod
    def upload_enrollment_portrait(
        cls,
        file_bytes: bytes,
        roll_number: str,
    ) -> str:
        # Use an opaque non-PII identifier so roll numbers never leak into object names or provider tags.
        _ = roll_number
        pid = f"portrait_{uuid.uuid4().hex}"
        res = cls.upload_image(
            file_bytes=file_bytes,
            folder="k2_frs/enrollments",
            public_id=pid,
            tags=["enrollment"],
        )
        return res["url"]

    @classmethod
    def upload_classroom_frame(
        cls,
        file_bytes: bytes,
        session_id: str,
        frame_index: int,
    ) -> str:
        pid = f"frame_{frame_index}_{uuid.uuid4().hex[:8]}"
        res = cls.upload_image(
            file_bytes=file_bytes,
            folder=f"k2_frs/sessions/{session_id}",
            public_id=pid,
            tags=["session", session_id],
        )
        return res["url"]

    @classmethod
    def load_image_bytes(cls, path_or_url: str) -> bytes:
        """
        Retrieves raw bytes from a validated Cloudinary URL (SSRF-protected & bounded)
        or an authorized local storage file path.
        """
        if not path_or_url:
            raise ValueError("Empty image path or URL provided.")

        lowered = path_or_url.strip().lower()
        if "://" in lowered:
            safe_url = _validate_safe_remote_url(path_or_url)
            opener = urllib.request.build_opener(_NoPrivateRedirectHandler)
            req = urllib.request.Request(
                safe_url,
                headers={"User-Agent": "FRS-K2-Storage/1.0"},
            )
            with opener.open(req, timeout=15) as resp:
                data = resp.read(_MAX_REMOTE_IMAGE_BYTES + 1)
                if len(data) > _MAX_REMOTE_IMAGE_BYTES:
                    raise ValueError("Remote image exceeded maximum permitted byte size.")
                return data
        else:
            p = Path(path_or_url).resolve()
            base_storage = Path(settings.STORAGE_DIR).resolve()
            try:
                p.relative_to(base_storage)
            except ValueError:
                if settings.ENVIRONMENT not in ("development", "test"):
                    raise ValueError("Unauthorized path traversal attempt outside storage directory.")
                repo_root = Path(__file__).resolve().parents[2]
                try:
                    p.relative_to(repo_root)
                except ValueError:
                    raise ValueError("Unauthorized path traversal attempt outside storage directory.")

            if not p.is_file():
                raise FileNotFoundError(f"Local image file not found: {path_or_url}")
            with open(p, "rb") as f:
                return f.read()
