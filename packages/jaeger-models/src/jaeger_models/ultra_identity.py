"""Verify Google identity and retain only the fields used by local account settings."""

from __future__ import annotations

import secrets

import httpx
import jwt

from .google_ai_ultra import GoogleSubscriptionAuthError

_KEYS = "https://www.googleapis.com/oauth2/v3/certs"
_ISSUERS = ("https://accounts.google.com", "accounts.google.com")


def verify_identity(token: str, client_id: str, nonce: str | None) -> tuple[str, dict[str, str]]:
    """Never trust a token-supplied key URL or pass credentials to the public key endpoint."""
    try:
        if not isinstance(token, str) or not token or len(token) > 16384:
            raise ValueError
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid or header.get("alg") != "RS256":
            raise ValueError
        response = httpx.get(_KEYS, timeout=10, follow_redirects=False, trust_env=False)
        if response.status_code != 200:
            raise ValueError
        keys = [item for item in response.json()["keys"] if item.get("kid") == kid
                and item.get("kty") == "RSA" and item.get("alg") == "RS256" and item.get("use") == "sig"]
        if len(keys) != 1:
            raise ValueError
        key = jwt.PyJWK.from_dict(keys[0]).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=_ISSUERS, audience=client_id,
                            options={"require": ["sub", "iss", "aud", "iat", "exp"]})
        aud = claims["aud"]
        if claims.get("azp", client_id) != client_id or (isinstance(aud, list) and len(aud) > 1 and "azp" not in claims):
            raise ValueError
        if nonce is not None and (not nonce or not secrets.compare_digest(claims.get("nonce", ""), nonce)):
            raise ValueError
        if not isinstance(claims["sub"], str) or not claims["sub"].strip():
            raise ValueError
        account = {}
        name = claims.get("name")
        email = claims.get("email")
        if isinstance(name, str) and name.strip():
            account["name"] = " ".join(name.split())[:120]
        if (claims.get("email_verified") is True and isinstance(email, str)
                and "@" in email and len(email) <= 320 and all(ch.isprintable() and not ch.isspace() for ch in email)):
            account["email"] = email
        return claims["sub"], account
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise GoogleSubscriptionAuthError("Could not verify this Google sign-in. Start again.") from None
