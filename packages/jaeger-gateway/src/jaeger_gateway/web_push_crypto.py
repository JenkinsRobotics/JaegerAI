"""G13 Web Push (RFC 8291 aes128gcm + RFC 8292 VAPID ES256) and inbound wakes service.

Stores VAPID keypair, browser push subscriptions, delivery audit logs, and
inbound wake records in a dedicated SQLite WAL database under the gateway state
directory. Never exposes VAPID private keys or raw subscription auth secrets in
API responses.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import base64
import json
import os
import struct
import time
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlparse

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

DEFAULT_CATEGORIES: tuple[str, ...] = ("approvals", "runs", "routines", "wakes", "messages")
VALID_CATEGORIES: frozenset[str] = frozenset(DEFAULT_CATEGORIES) | frozenset({"system", "tasks"})
VALID_URGENCIES: frozenset[str] = frozenset({"very-low", "low", "normal", "high"})
VALID_PRIORITIES: frozenset[str] = frozenset({"normal", "high", "urgent"})
DEFAULT_VAPID_SUBJECT = "mailto:jaeger@localhost"

PushSender = Callable[[str, bytes, dict[str, str]], Awaitable[tuple[int, str]]]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    raw = data.strip()
    if not raw:
        raise ValueError("Empty base64url value")
    pad = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def validate_push_endpoint(endpoint: str) -> tuple[str, str]:
    """Validate Web Push endpoint URL and return (normalized_endpoint, origin)."""
    ep = (endpoint or "").strip()
    if not ep or len(ep) > 2048:
        raise ValueError("Push endpoint must be a non-empty URL up to 2048 characters.")
    parsed = urlparse(ep)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Push endpoint must include a hostname.")
    if scheme == "https":
        pass
    elif scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}:
        pass
    else:
        raise ValueError("Push endpoint must use https:// (or loopback http:// for local testing).")
    origin = f"{scheme}://{parsed.netloc}"
    return ep, origin


def validate_push_keys(p256dh: str, auth: str) -> tuple[str, str]:
    """Validate base64url p256dh (65-byte uncompressed P-256 point) and auth (16-byte secret)."""
    try:
        pub_bytes = _b64url_decode(p256dh)
    except Exception as exc:
        raise ValueError("Invalid p256dh key encoding.") from exc
    if len(pub_bytes) != 65 or pub_bytes[0] != 0x04:
        raise ValueError("p256dh must be a 65-byte uncompressed P-256 public key.")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)
    except Exception as exc:
        raise ValueError("p256dh is not a valid P-256 curve point.") from exc

    try:
        auth_bytes = _b64url_decode(auth)
    except Exception as exc:
        raise ValueError("Invalid auth secret encoding.") from exc
    if len(auth_bytes) < 16 or len(auth_bytes) > 32:
        raise ValueError("auth secret must be 16-32 bytes.")
    return _b64url_encode(pub_bytes), _b64url_encode(auth_bytes)


def generate_vapid_keypair() -> tuple[str, str]:
    """Generate an EC P-256 VAPID keypair, returning (public_key_b64url, private_key_pem)."""
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    return _b64url_encode(pub_bytes), priv_pem


def build_vapid_headers(
    endpoint: str,
    *,
    public_key_b64: str,
    private_key_pem: str,
    subject: str = DEFAULT_VAPID_SUBJECT,
    ttl_seconds: int = 12 * 3600,
    now: float | None = None,
) -> dict[str, str]:
    """Build RFC 8292 VAPID Authorization and Crypto-Key headers signed with ES256."""
    _, origin = validate_push_endpoint(endpoint)
    ts = int(time.time() if now is None else now)
    header = _b64url_encode(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("utf-8"))
    claims = _b64url_encode(
        json.dumps({"aud": origin, "exp": ts + max(60, min(ttl_seconds, 24 * 3600)), "sub": subject}, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    priv = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    if not isinstance(priv, ec.EllipticCurvePrivateKey):
        raise ValueError("VAPID private key must be an EC private key.")
    der_sig = priv.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    jwt_token = f"{header}.{claims}.{_b64url_encode(raw_sig)}"
    return {
        "Authorization": f"vapid t={jwt_token}, k={public_key_b64}",
        "Crypto-Key": f"p256ecdsa={public_key_b64}",
    }


def encrypt_web_push_payload(payload: bytes, *, p256dh_b64: str, auth_b64: str) -> bytes:
    """Encrypt Web Push payload using RFC 8291 / RFC 8188 aes128gcm content coding."""
    ua_pub_bytes = _b64url_decode(p256dh_b64)
    auth_secret = _b64url_decode(auth_b64)
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_bytes)

    as_priv = ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = as_priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    ecdh_secret = as_priv.exchange(ec.ECDH(), ua_pub)

    key_info = b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes
    ikm = HKDF(algorithm=hashes.SHA256(), length=32, salt=auth_secret, info=key_info).derive(ecdh_secret)

    salt = os.urandom(16)
    cek = HKDF(algorithm=hashes.SHA256(), length=16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(algorithm=hashes.SHA256(), length=12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)

    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + struct.pack("!I", 4096) + bytes([len(as_pub_bytes)]) + as_pub_bytes
    return header + ciphertext


async def _default_http_sender(endpoint: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
    timeout = aiohttp.ClientTimeout(total=10.0)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(endpoint, data=body, headers=headers) as resp:
            text = (await resp.text())[:500]
            return resp.status, text


def _normalize_categories(categories: Sequence[str] | None) -> list[str]:
    if categories is None:
        return list(DEFAULT_CATEGORIES)
    out: list[str] = []
    for item in categories:
        cat = str(item or "").strip().lower()
        if cat and cat in VALID_CATEGORIES and cat not in out:
            out.append(cat)
    return out


