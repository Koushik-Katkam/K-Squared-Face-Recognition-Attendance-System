"""
K² FRS — Asymmetric ECDSA P-256 Signing & Canonical Verification for Class Packs (NEW-32).
Prevents embedding server signing secrets in mobile clients while authenticating the entire
canonical class pack (faculty binding, offering ID, model metadata, expiry, and students).
"""

import base64
import hashlib
import json
import os
from typing import Any, Dict, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature

from app.core.config import settings

_SIGNATURE_EXCLUDE_KEYS = frozenset({"signature", "signature_algorithm", "integrity_hmac_sha256"})
_SECP256R1_ORDER = int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16)


def _canonicalize_obj(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _canonicalize_obj(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, list):
        return [_canonicalize_obj(v) for v in value]
    return value


def canonical_pack_bytes(pack_payload: Dict[str, Any]) -> bytes:
    """Produces deterministic UTF-8 compact JSON bytes over all signed class-pack fields."""
    signable = {
        k: v for k, v in pack_payload.items() if k not in _SIGNATURE_EXCLUDE_KEYS
    }
    normalized = _canonicalize_obj(signable)
    return json.dumps(normalized, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode("utf-8")


def _load_signing_private_key() -> ec.EllipticCurvePrivateKey:
    pem_env = os.getenv("CLASS_PACK_SIGNING_PRIVATE_KEY_PEM")
    if pem_env and pem_env.strip():
        loaded = serialization.load_pem_private_key(pem_env.strip().encode("utf-8"), password=None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey):
            raise TypeError("CLASS_PACK_SIGNING_PRIVATE_KEY_PEM must be an EC private key.")
        return loaded

    if settings.ENVIRONMENT == "production":
        raise RuntimeError(
            "CLASS_PACK_SIGNING_PRIVATE_KEY_PEM is mandatory in production for asymmetric class-pack signing."
        )

    # Deterministic development/test key derived from configured SECRET_KEY (never used in production)
    digest = hashlib.sha256(f"k2-class-pack-ecdsa-dev:{settings.SECRET_KEY}".encode("utf-8")).digest()
    scalar = (int.from_bytes(digest, "big") % (_SECP256R1_ORDER - 1)) + 1
    return ec.derive_private_key(scalar, ec.SECP256R1())


def get_public_key_uncompressed_b64() -> str:
    """Returns Base64-encoded uncompressed SEC1 EC point (0x04 || X || Y, 65 bytes) for client verification."""
    priv = _load_signing_private_key()
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return base64.b64encode(pub_bytes).decode("ascii")


def sign_class_pack(pack_payload: Dict[str, Any]) -> str:
    """
    Signs the complete canonical class-pack payload with ECDSA P-256 (SHA-256),
    returning Base64 raw 64-byte IEEE P1363 signature (r || s).
    """
    priv = _load_signing_private_key()
    msg_bytes = canonical_pack_bytes(pack_payload)
    der_sig = priv.sign(msg_bytes, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return base64.b64encode(raw_sig).decode("ascii")


def verify_class_pack_signature(
    pack_payload: Dict[str, Any],
    signature_b64: str,
    public_key_b64: Optional[str] = None,
) -> bool:
    """Verifies a Base64 P1363 ECDSA P-256 signature against the canonical pack representation."""
    try:
        raw_sig = base64.b64decode(signature_b64, validate=True)
        if len(raw_sig) != 64:
            return False
        r = int.from_bytes(raw_sig[:32], "big")
        s = int.from_bytes(raw_sig[32:], "big")
        der_sig = encode_dss_signature(r, s)

        pub_b64 = public_key_b64 or get_public_key_uncompressed_b64()
        pub_bytes = base64.b64decode(pub_b64, validate=True)
        pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)
        pub_key.verify(der_sig, canonical_pack_bytes(pack_payload), ec.ECDSA(hashes.SHA256()))
        return True
    except (ValueError, InvalidSignature, Exception):
        return False
