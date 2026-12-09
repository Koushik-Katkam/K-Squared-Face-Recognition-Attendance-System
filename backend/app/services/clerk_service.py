"""
K² FRS — Clerk Backend API Client & Staff Directory Synchronization.
Never logs or returns Clerk secret keys. All requests execute with bounded timeouts,
identity encoding (no stacked decompression), disabled redirects, and strict identifier checks.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.core.errors import AuthenticationError, BusinessRuleViolationError, UpstreamServiceError

logger = logging.getLogger(__name__)

CLERK_API_BASE = "https://api.clerk.com/v1"
_MAX_CLERK_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB hard ceiling (mitigates httpx CWE-409/CWE-770)
_CLERK_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,80}$")


class ClerkService:
    """Thin, defensive client around Clerk's v1 Backend REST API."""

    @staticmethod
    def _headers() -> Dict[str, str]:
        secret = (settings.CLERK_SECRET_KEY or "").strip()
        if not secret:
            raise AuthenticationError(
                "Clerk secret key is not configured on this server.",
                reason_code="CLERK_NOT_CONFIGURED",
            )
        return {
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            # Disable stacked response decompression to mitigate upstream compression amplification.
            "Accept-Encoding": "identity",
            "User-Agent": "K2-FRS-ControlPlane/2.0",
        }

    @staticmethod
    def _safe_identifier(value: str, label: str) -> str:
        """Strictly validates an opaque Clerk identifier before constructing any API path."""
        cleaned = (value or "").strip()
        if not _CLERK_ID_PATTERN.fullmatch(cleaned):
            raise BusinessRuleViolationError(
                f"Invalid Clerk {label} format.",
                reason_code="INVALID_CLERK_IDENTIFIER",
            )
        return quote(cleaned, safe="")

    @classmethod
    def _request(
        cls,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> httpx.Response:
        """Executes a bounded, non-redirecting request strictly against api.clerk.com."""
        target = httpx.URL(f"{CLERK_API_BASE}{path}")
        if target.scheme != "https" or target.host != "api.clerk.com":
            raise BusinessRuleViolationError("Invalid Clerk API target.", reason_code="INVALID_CLERK_TARGET")

        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            with client.stream(
                method,
                target,
                params=params,
                json=json_body,
                headers=cls._headers(),
            ) as stream_resp:
                encoding = (stream_resp.headers.get("content-encoding") or "").strip().lower()
                if encoding and encoding != "identity":
                    raise UpstreamServiceError(
                        "Rejected compressed upstream Clerk response.",
                        reason_code="CLERK_UNSAFE_RESPONSE",
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in stream_resp.iter_raw():
                    total += len(chunk)
                    if total > _MAX_CLERK_RESPONSE_BYTES:
                        raise UpstreamServiceError(
                            "Clerk upstream response exceeded safe memory limit.",
                            reason_code="CLERK_RESPONSE_TOO_LARGE",
                        )
                    chunks.append(chunk)
                return httpx.Response(
                    status_code=stream_resp.status_code,
                    headers=stream_resp.headers,
                    content=b"".join(chunks),
                    request=stream_resp.request,
                )

    @staticmethod
    def _parse_json(resp: httpx.Response) -> Any:
        try:
            return json.loads(resp.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UpstreamServiceError(
                "Received malformed JSON payload from Clerk upstream service.",
                reason_code="CLERK_INVALID_RESPONSE",
            ) from exc

    @staticmethod
    def is_configured() -> bool:
        return bool(settings.USE_CLERK_AUTH and (settings.CLERK_SECRET_KEY or "").strip() and settings.resolved_clerk_issuer())

    @staticmethod
    def extract_verified_emails(clerk_user: Dict[str, Any]) -> List[str]:
        """Returns verified email addresses for a Clerk user, primary first."""
        primary_id = clerk_user.get("primary_email_address_id")
        verified: List[str] = []
        primary_email: Optional[str] = None
        for entry in clerk_user.get("email_addresses") or []:
            addr = (entry.get("email_address") or "").strip().lower()
            if not addr:
                continue
            status = (entry.get("verification") or {}).get("status")
            if status == "verified":
                if entry.get("id") == primary_id:
                    primary_email = addr
                elif addr not in verified:
                    verified.append(addr)
        if primary_email:
            return [primary_email, *[e for e in verified if e != primary_email]]
        return verified

    @classmethod
    def get_clerk_user(cls, clerk_user_id: str) -> Dict[str, Any]:
        safe_uid = cls._safe_identifier(clerk_user_id, "user ID")
        try:
            resp = cls._request("GET", f"/users/{safe_uid}")
        except httpx.HTTPError as exc:
            raise AuthenticationError(
                "Unable to verify Clerk account profile with upstream provider.",
                reason_code="CLERK_UPSTREAM_UNAVAILABLE",
            ) from exc
        if resp.status_code == 404:
            raise AuthenticationError("Clerk account no longer exists.", reason_code="CLERK_USER_NOT_FOUND")
        if resp.status_code >= 400:
            raise AuthenticationError(
                "Clerk account verification rejected by provider.",
                reason_code="CLERK_UPSTREAM_ERROR",
            )
        payload = cls._parse_json(resp)
        if not isinstance(payload, dict):
            raise UpstreamServiceError(
                "Unexpected Clerk user profile payload shape.",
                reason_code="CLERK_INVALID_RESPONSE",
            )
        return payload

    @classmethod
    def find_clerk_user_by_email(cls, email: str) -> Optional[Dict[str, Any]]:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return None
        try:
            resp = cls._request(
                "GET",
                "/users",
                params={"email_address[]": email.strip().lower(), "limit": 5},
            )
        except httpx.HTTPError as exc:
            logger.warning("Clerk user lookup failed for email lookup: %s", exc)
            return None
        if resp.status_code == 200:
            users = cls._parse_json(resp)
            if isinstance(users, list):
                return users[0] if users else None
            raise UpstreamServiceError(
                "Unexpected Clerk user lookup payload shape.",
                reason_code="CLERK_INVALID_RESPONSE",
            )
        return None

    @classmethod
    def list_users(cls, limit: int = 100) -> List[Dict[str, Any]]:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return []
        try:
            resp = cls._request("GET", "/users", params={"limit": limit})
        except httpx.HTTPError as exc:
            logger.warning("Clerk list_users unavailable: %s", exc)
            return []
        if resp.status_code == 200:
            data = cls._parse_json(resp)
            if isinstance(data, list):
                return data
            raise UpstreamServiceError(
                "Unexpected Clerk user directory payload shape.",
                reason_code="CLERK_INVALID_RESPONSE",
            )
        return []

    @classmethod
    def list_invitations(cls, limit: int = 100) -> List[Dict[str, Any]]:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return []
        try:
            resp = cls._request("GET", "/invitations", params={"limit": limit, "status": "pending"})
        except httpx.HTTPError as exc:
            logger.warning("Clerk list_invitations unavailable: %s", exc)
            return []
        if resp.status_code == 200:
            data = cls._parse_json(resp)
            if isinstance(data, list):
                return data
            raise UpstreamServiceError(
                "Unexpected Clerk invitations payload shape.",
                reason_code="CLERK_INVALID_RESPONSE",
            )
        return []

    @classmethod
    def invite_or_sync_user(
        cls,
        *,
        email: str,
        role: str,
        department_id: Optional[str],
        send_invite: bool = True,
    ) -> Dict[str, Any]:
        """
        If the user already exists in Clerk, syncs their K² metadata.
        Otherwise issues a Clerk invitation (when send_invite=True) so they can log in immediately.
        """
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return {"status": "LOCAL_ONLY", "clerk_user_id": None, "invitation_id": None}

        metadata = {"k2_role": role, **({"department_id": department_id} if department_id else {})}
        existing = cls.find_clerk_user_by_email(email)
        if existing:
            clerk_id = cls._safe_identifier(str(existing["id"]), "user ID")
            try:
                cls._request("PATCH", f"/users/{clerk_id}/metadata", json_body={"public_metadata": metadata})
            except httpx.HTTPError as exc:
                logger.warning("Clerk metadata sync failed: %s", exc)
            return {"status": "CLERK_ACTIVE", "clerk_user_id": clerk_id, "invitation_id": None}

        if not send_invite:
            return {"status": "PENDING_CLERK_SIGNIN", "clerk_user_id": None, "invitation_id": None}

        try:
            resp = cls._request(
                "POST",
                "/invitations",
                json_body={
                    "email_address": email.strip().lower(),
                    "public_metadata": metadata,
                    "ignore_existing": True,
                },
            )
            if resp.status_code in (200, 201):
                inv = cls._parse_json(resp)
                return {
                    "status": "INVITED",
                    "clerk_user_id": None,
                    "invitation_id": inv.get("id") if isinstance(inv, dict) else None,
                }
            raise BusinessRuleViolationError(
                f"Clerk invitation request failed ({resp.status_code}).",
                reason_code="CLERK_INVITE_FAILED",
            )
        except httpx.HTTPError as exc:
            raise BusinessRuleViolationError(
                "Unable to contact Clerk to issue invitation.",
                reason_code="CLERK_UPSTREAM_UNAVAILABLE",
            ) from exc

    @classmethod
    def revoke_invitation(cls, invitation_id: str) -> None:
        safe_id = cls._safe_identifier(invitation_id, "invitation ID")
        try:
            resp = cls._request("POST", f"/invitations/{safe_id}/revoke")
        except httpx.HTTPError as exc:
            raise BusinessRuleViolationError(
                "Unable to contact Clerk to revoke invitation.",
                reason_code="CLERK_UPSTREAM_UNAVAILABLE",
            ) from exc
        if resp.status_code >= 400 and resp.status_code != 404:
            raise BusinessRuleViolationError(
                "Failed to revoke Clerk invitation.",
                reason_code="CLERK_REVOKE_FAILED",
            )

    @classmethod
    def set_user_banned(cls, clerk_user_id: str, banned: bool) -> None:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return
        safe_uid = cls._safe_identifier(clerk_user_id, "user ID")
        endpoint = f"/users/{safe_uid}/ban" if banned else f"/users/{safe_uid}/unban"
        try:
            cls._request("POST", endpoint)
        except httpx.HTTPError as exc:
            logger.warning("Clerk user %s sync warning: %s", "ban" if banned else "unban", exc)
