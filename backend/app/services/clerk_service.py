"""
K² FRS — Clerk Backend API Client & Staff Directory Synchronization.
Never logs or returns Clerk secret keys. All requests execute with bounded timeouts.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import settings
from app.core.errors import AuthenticationError, BusinessRuleViolationError

logger = logging.getLogger(__name__)

CLERK_API_BASE = "https://api.clerk.com/v1"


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
            "User-Agent": "K2-FRS-ControlPlane/2.0",
        }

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
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(f"{CLERK_API_BASE}/users/{clerk_user_id}", headers=cls._headers())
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
        return resp.json()

    @classmethod
    def find_clerk_user_by_email(cls, email: str) -> Optional[Dict[str, Any]]:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return None
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(
                    f"{CLERK_API_BASE}/users",
                    params={"email_address[]": email.strip().lower(), "limit": 5},
                    headers=cls._headers(),
                )
            if resp.status_code == 200:
                users = resp.json()
                if isinstance(users, list) and users:
                    return users[0]
        except httpx.HTTPError as exc:
            logger.warning("Clerk user lookup failed for email lookup: %s", exc)
        return None

    @classmethod
    def list_users(cls, limit: int = 100) -> List[Dict[str, Any]]:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return []
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(f"{CLERK_API_BASE}/users", params={"limit": limit}, headers=cls._headers())
            if resp.status_code == 200 and isinstance(resp.json(), list):
                return resp.json()
        except httpx.HTTPError as exc:
            logger.warning("Clerk list_users unavailable: %s", exc)
        return []

    @classmethod
    def list_invitations(cls, limit: int = 100) -> List[Dict[str, Any]]:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return []
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(
                    f"{CLERK_API_BASE}/invitations",
                    params={"limit": limit, "status": "pending"},
                    headers=cls._headers(),
                )
            if resp.status_code == 200 and isinstance(resp.json(), list):
                return resp.json()
        except httpx.HTTPError as exc:
            logger.warning("Clerk list_invitations unavailable: %s", exc)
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
            clerk_id = existing["id"]
            try:
                with httpx.Client(timeout=10.0) as client:
                    client.patch(
                        f"{CLERK_API_BASE}/users/{clerk_id}/metadata",
                        json={"public_metadata": metadata},
                        headers=cls._headers(),
                    )
            except httpx.HTTPError as exc:
                logger.warning("Clerk metadata sync failed: %s", exc)
            return {"status": "CLERK_ACTIVE", "clerk_user_id": clerk_id, "invitation_id": None}

        if not send_invite:
            return {"status": "PENDING_CLERK_SIGNIN", "clerk_user_id": None, "invitation_id": None}

        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(
                    f"{CLERK_API_BASE}/invitations",
                    json={
                        "email_address": email.strip().lower(),
                        "public_metadata": metadata,
                        "ignore_existing": True,
                    },
                    headers=cls._headers(),
                )
            if resp.status_code in (200, 201):
                inv = resp.json()
                return {
                    "status": "INVITED",
                    "clerk_user_id": None,
                    "invitation_id": inv.get("id"),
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
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(f"{CLERK_API_BASE}/invitations/{invitation_id}/revoke", headers=cls._headers())
        if resp.status_code >= 400 and resp.status_code != 404:
            raise BusinessRuleViolationError(
                "Failed to revoke Clerk invitation.",
                reason_code="CLERK_REVOKE_FAILED",
            )

    @classmethod
    def set_user_banned(cls, clerk_user_id: str, banned: bool) -> None:
        if not (settings.CLERK_SECRET_KEY or "").strip():
            return
        action = "ban" if banned else "unban"
        try:
            with httpx.Client(timeout=10.0) as client:
                client.post(f"{CLERK_API_BASE}/users/{clerk_user_id}/{action}", headers=cls._headers())
        except httpx.HTTPError as exc:
            logger.warning("Clerk user %s sync warning: %s", action, exc)
