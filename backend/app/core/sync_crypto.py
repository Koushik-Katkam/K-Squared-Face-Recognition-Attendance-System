"""
K² FRS — End-to-End Authenticated Envelope Encryption for Sync Transport.
Implements ECDH P-256 (secp256r1) + HKDF-SHA256 + AES-256-GCM using standard primitives.
Both server responses and client uploads are AEAD-encrypted inside application envelopes.
"""

import base64
import hashlib
import os
import threading
from dataclasses import dataclass
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings

_SYNC_PROTOCOL_INFO = b"k2-e2ee-sync-v1"


@dataclass(frozen=True)
class EncryptedEnvelope:
    key_id: str
    sender_point_b64: str
    salt_b64: str
    nonce_b64: str
    ciphertext_b64: str
    aad: str


class SyncCryptoAuthority:
    """Manages server EC P-256 identity keypair and stateless per-request E2EE sealing."""

    _lock = threading.Lock()
    _private_key: Optional[ec.EllipticCurvePrivateKey] = None
    _key_id: Optional[str] = None

    @classmethod
    def _ensure_server_keypair(cls) -> tuple[ec.EllipticCurvePrivateKey, str]:
        with cls._lock:
            if cls._private_key is not None and cls._key_id is not None:
                return cls._private_key, cls._key_id

            pem_raw = settings.SYNC_E2EE_PRIVATE_KEY_PEM.get_secret_value().strip()
            if pem_raw:
                loaded = serialization.load_pem_private_key(pem_raw.encode("utf-8"), password=None)
                if not isinstance(loaded, ec.EllipticCurvePrivateKey) or not isinstance(
                    loaded.curve, ec.SECP256R1
                ):
                    raise ValueError("SYNC_E2EE_PRIVATE_KEY_PEM must be an EC P-256 (secp256r1) private key.")
                priv = loaded
            else:
                if settings.ENVIRONMENT in ("production", "staging"):
                    raise ValueError(
                        "SYNC_E2EE_PRIVATE_KEY_PEM must be explicitly configured in production and staging."
                    )
                priv = ec.generate_private_key(ec.SECP256R1())

            pub_bytes = priv.public_key().public_bytes(
                encoding=serialization.Encoding.X962,
                format=serialization.PublicFormat.UncompressedPoint,
            )
            kid = hashlib.sha256(pub_bytes).hexdigest()[:16]
            cls._private_key = priv
            cls._key_id = kid
            return priv, kid

    @classmethod
    def get_public_key_descriptor(cls) -> dict[str, str]:
        priv, kid = cls._ensure_server_keypair()
        pub_bytes = priv.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        return {
            "key_id": kid,
            "public_key_point_b64": base64.b64encode(pub_bytes).decode("ascii"),
            "algorithm": "ECDH-P256-HKDF-SHA256-AES256GCM",
        }

    @classmethod
    def _derive_aead_key(
        cls,
        *,
        server_priv: ec.EllipticCurvePrivateKey,
        peer_point_b64: str,
        salt: bytes,
        aad: bytes,
    ) -> AESGCM:
        peer_bytes = base64.b64decode(peer_point_b64)
        peer_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), peer_bytes)
        shared_secret = server_priv.exchange(ec.ECDH(), peer_pub)
        aes_key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=_SYNC_PROTOCOL_INFO + b"|" + aad,
        ).derive(shared_secret)
        return AESGCM(aes_key)

    @classmethod
    def decrypt_from_client(cls, envelope: EncryptedEnvelope, *, expected_aad: str) -> bytes:
        priv, kid = cls._ensure_server_keypair()
        if envelope.key_id != kid:
            raise ValueError("Sync key version mismatch; refresh sync public key.")
        if envelope.aad != expected_aad:
            raise ValueError("Sync envelope binding mismatch.")

        salt = base64.b64decode(envelope.salt_b64)
        nonce = base64.b64decode(envelope.nonce_b64)
        ciphertext = base64.b64decode(envelope.ciphertext_b64)
        if len(salt) != 16 or len(nonce) != 12:
            raise ValueError("Invalid cryptographic salt or nonce length.")

        aad_bytes = expected_aad.encode("utf-8")
        aead = cls._derive_aead_key(
            server_priv=priv,
            peer_point_b64=envelope.sender_point_b64,
            salt=salt,
            aad=aad_bytes,
        )
        try:
            return aead.decrypt(nonce, ciphertext, aad_bytes)
        except InvalidTag as exc:
            raise ValueError("Sync envelope authentication tag failed.") from exc

    @classmethod
    def encrypt_for_client(
        cls,
        *,
        plaintext: bytes,
        client_point_b64: str,
        aad: str,
    ) -> EncryptedEnvelope:
        priv, kid = cls._ensure_server_keypair()
        # Generate a fresh per-response EC P-256 ephemeral server key so forward secrecy holds.
        eph_priv = ec.generate_private_key(ec.SECP256R1())
        eph_pub_bytes = eph_priv.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        salt = os.urandom(16)
        nonce = os.urandom(12)
        aad_bytes = aad.encode("utf-8")

        aead = cls._derive_aead_key(
            server_priv=eph_priv,
            peer_point_b64=client_point_b64,
            salt=salt,
            aad=aad_bytes,
        )
        ciphertext = aead.encrypt(nonce, plaintext, aad_bytes)
        _ = priv  # server identity key id ties into key_id
        return EncryptedEnvelope(
            key_id=kid,
            sender_point_b64=base64.b64encode(eph_pub_bytes).decode("ascii"),
            salt_b64=base64.b64encode(salt).decode("ascii"),
            nonce_b64=base64.b64encode(nonce).decode("ascii"),
            ciphertext_b64=base64.b64encode(ciphertext).decode("ascii"),
            aad=aad,
        )
